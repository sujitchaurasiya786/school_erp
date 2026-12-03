# school erp

## Fees implementation phases

The [School ERP SRS](.agents/rules/srs.md) defines fees in §3.5, reports in §3.12,
and security, audit, and access controls in §§4–6.

| Phase | Workflow |
| --- | --- |
| 1. Finance foundations | Secure the existing fee setup, invoice, and receipt APIs. Scope financial data to authorized classes, sections, or linked students. Validate offline collections and record accounting changes in the audit log. |
| 2. Fee setup and billing | Provide fee setup screens and link structures to class records and invoices to verified enrollments. Preview and generate invoices in batches per academic year and billing period. Snapshot charge details, support the SRS frequencies, and prevent duplicate invoices on retries. Add transport charges using verified route allocations. |
| 3. Collection and receipts | Search for a student, select an outstanding invoice, confirm cash, cheque, or UPI details, and print or reprint the receipt. Use idempotency keys for submissions and verify concurrent collections and reversals on MySQL. |
| 4. Adjustments and refunds | Configure late fines, approve concessions, and request and approve refunds. Record each approved adjustment or reversal against the original transaction. |
| 5. Dues and reconciliation | Add class, section, academic year, and date filters. Reconcile collections, dues, and defaulter reports with the ledger. Provide authorized CSV/Excel exports. |

After deploying the first phase, run `python backend/manage.py sync_permissions`
and assign the finance permissions to applicable roles. Fee setup and invoice
management require school-wide assignments. Receipt viewing, payment collection,
and reversal are separate permissions. Invoice edits cover title and due date.
