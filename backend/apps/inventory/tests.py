from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from django.db import connections
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.urls import reverse
from rest_framework.test import APIClient

from apps.identity.models import User
from apps.inventory.models import InventoryItem, StockMovement, StockMovementType
from apps.inventory.serializers import InventoryItemSerializer, StockMovementSerializer
from apps.rbac.models import Permission, Role, UserRoleAssignment
from common.exceptions import SchoolERPException


class StockMovementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create(username='inventory-admin', email='admin@example.com', is_superuser=True)
        cls.manager = User.objects.create(username='inventory-manager', email='inventory@example.com')
        permission = Permission.objects.create(
            module='inventory', action='change', codename='inventory.assets.manage', name='Manage Inventory',
        )
        role = Role.objects.create(code='inventory-manager', name='Inventory manager')
        role.permissions.add(permission)
        UserRoleAssignment.objects.create(user=cls.manager, role=role)
        cls.item = InventoryItem.objects.create(name='Pencil', code='PENCIL-01')

    def setUp(self):
        self.api = APIClient()
        self.api.force_authenticate(self.admin)
        self.movements_url = reverse('stock-movement-list')
        self.item_url = reverse('inventory-item-detail', args=[self.item.pk])

    def move(self, movement_type, quantity):
        return self.api.post(self.movements_url, {
            'item': self.item.pk, 'movement_type': movement_type, 'quantity': quantity,
        }, format='json')

    def test_manager_can_record_movement_and_invalid_movements_preserve_stock(self):
        self.api.force_authenticate(self.manager)
        for movement_type, quantity, expected_stock in (
            (StockMovementType.PURCHASE, 10, 10),
            (StockMovementType.ISSUE, 3, 7),
            (StockMovementType.RETURN, 1, 8),
            (StockMovementType.DISPOSAL, 2, 6),
        ):
            with self.subTest(movement_type=movement_type):
                response = self.move(movement_type, quantity)
                self.assertEqual(response.status_code, 201, response.data)
                self.assertEqual(response.data['actor'], self.manager.pk)
                self.item.refresh_from_db()
                self.assertEqual(self.item.current_stock, expected_stock)

        for movement_type, quantity in (
            (StockMovementType.PURCHASE, 0),
            (StockMovementType.RETURN, -1),
            (StockMovementType.ISSUE, 'invalid'),
            (StockMovementType.DISPOSAL, 7),
        ):
            with self.subTest(movement_type=movement_type, quantity=quantity):
                self.assertEqual(self.move(movement_type, quantity).status_code, 400)
        self.item.refresh_from_db()
        self.assertEqual(self.item.current_stock, 6)
        self.assertEqual(StockMovement.objects.filter(item=self.item).count(), 4)

    def test_movement_failure_rolls_back_stock(self):
        with patch.object(StockMovementSerializer, 'save', side_effect=SchoolERPException('Save failed.')):
            self.assertEqual(self.move(StockMovementType.PURCHASE, 5).status_code, 400)
        self.item.refresh_from_db()
        self.assertEqual(self.item.current_stock, 0)
        self.assertFalse(self.item.movements.exists())

    def test_recorded_movements_and_their_item_cannot_be_deleted_or_rewritten(self):
        purchase = self.move(StockMovementType.PURCHASE, 5)
        self.assertEqual(purchase.status_code, 201, purchase.data)
        self.assertEqual(self.move(StockMovementType.ISSUE, 5).status_code, 201)
        detail_url = reverse('stock-movement-detail', args=[purchase.data['id']])
        self.assertEqual(self.api.patch(detail_url, {'quantity': 20}, format='json').status_code, 405)
        self.assertEqual(self.api.delete(detail_url).status_code, 405)
        self.assertEqual(self.api.delete(self.item_url).status_code, 409)
        self.assertEqual(StockMovement.objects.get(pk=purchase.data['id']).quantity, 5)
        self.item.refresh_from_db()
        self.assertEqual(self.item.current_stock, 0)

    def test_item_edit_keeps_stock_posted_after_the_item_was_read(self):
        def post_movement_before_item_save(serializer, attrs):
            self.assertEqual(self.move(StockMovementType.PURCHASE, 5).status_code, 201)
            return attrs

        with patch.object(InventoryItemSerializer, 'validate', post_movement_before_item_save):
            response = self.api.patch(self.item_url, {'name': 'Blue pencil', 'current_stock': 99}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.item.refresh_from_db()
        self.assertEqual(self.item.name, 'Blue pencil')
        self.assertEqual(self.item.current_stock, 5)
        self.assertEqual(response.data['current_stock'], 5)


class ConcurrentStockMovementTests(TransactionTestCase):
    @skipUnlessDBFeature('has_select_for_update')
    def test_two_issues_cannot_both_spend_the_same_stock(self):
        admin = User.objects.create(
            username='concurrent-inventory-admin', email='inventory@example.com', is_superuser=True,
        )
        item = InventoryItem.objects.create(name='Pencil', code='PENCIL-01', current_stock=5)
        moves_url = reverse('stock-movement-list')
        ready = Barrier(2, timeout=10)

        def wait_after_reading_item(serializer, attrs):
            ready.wait()
            return attrs

        def issue():
            api = APIClient()
            api.force_authenticate(admin)
            try:
                return api.post(moves_url, {
                    'item': item.pk, 'movement_type': StockMovementType.ISSUE, 'quantity': 4,
                }, format='json').status_code
            finally:
                connections.close_all()

        with patch.object(StockMovementSerializer, 'validate', wait_after_reading_item):
            with ThreadPoolExecutor(max_workers=2) as pool:
                first = pool.submit(issue)
                second = pool.submit(issue)
                self.assertCountEqual([first.result(), second.result()], [201, 400])

        item.refresh_from_db()
        self.assertEqual(item.current_stock, 1)
        self.assertEqual(item.movements.count(), 1)
