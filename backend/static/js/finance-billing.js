const billingStructure = document.getElementById('id_structure');
const billingStudents = document.getElementById('billing-students');

async function loadBillingStudents() {
    const structureId = billingStructure.value;
    billingStudents.replaceChildren();
    if (!structureId) return;

    const url = new URL(billingStudents.dataset.url, window.location.href);
    url.searchParams.set('structure', structureId);
    try {
        const response = await fetch(url, {headers: {'Accept': 'application/json'}});
        if (!response.ok) return;
        const {students} = await response.json();
        if (billingStructure.value !== structureId) return;
        billingStudents.replaceChildren(...students.map(student => {
            const option = document.createElement('option');
            option.value = student.admission_number;
            option.label = student.name;
            return option;
        }));
    } catch {
        // Staff can enter an admission number if suggestions are unavailable.
    }
}

billingStructure.addEventListener('change', loadBillingStudents);
loadBillingStudents();
