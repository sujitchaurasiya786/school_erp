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

## Codex subagents

Open this repository as a trusted local Codex project, then start a chat and ask
for a profile by name. Include the ERP workflow, what the agent may change, and
what result you want. Codex delegates the task and brings the result back to the
main chat. Inspect agent threads in the app or use `/subagents` in the interactive
CLI. [Codex subagent documentation](https://learn.chatgpt.com/docs/agent-configuration/subagents)

Try one of these prompts in your project chat.

- “Use `api-tester` to run the existing fee receipt tests and report any failures. Keep the review read-only.”
- “Have `backend-architect` implement the fee refund change in SRS §3.5. Then have `api-tester` verify the refund workflow and `code-reviewer` review the diff.”
- “In parallel, have `accessibility-auditor` review keyboard navigation on the fee collection screen and `bookkeeper-controller` review how reversals appear in the day book. Return both sets of findings in one summary.”

### Available profiles

These 15 project profiles are adapted from [Agency Agents](https://github.com/msitarzewski/agency-agents/).

| Profile | When to use it |
| --- | --- |
| [backend-architect](.codex/agents/backend-architect.toml) | Django services, DRF endpoints, and transactional workflows |
| [frontend-developer](.codex/agents/frontend-developer.toml) | Django dashboard templates and the React attendance interface |
| [database-optimizer](.codex/agents/database-optimizer.toml) | MySQL queries, indexes, migrations, and locking |
| [api-tester](.codex/agents/api-tester.toml) | API contracts, role and scope checks, and workflow regressions |
| [code-reviewer](.codex/agents/code-reviewer.toml) | Diff review for correctness, data integrity, and regressions |
| [appsec-engineer](.codex/agents/appsec-engineer.toml) | Defensive review of RBAC, private data, and audit trails |
| [test-automation-engineer](.codex/agents/test-automation-engineer.toml) | Browser tests for admissions, attendance, and fee collection |
| [accessibility-auditor](.codex/agents/accessibility-auditor.toml) | Keyboard, screen-reader, and accessibility review |
| [ui-designer](.codex/agents/ui-designer.toml) | Dashboard layout, navigation, forms, and interaction states |
| [analytics-reporter](.codex/agents/analytics-reporter.toml) | Operational metrics, dashboards, and exports |
| [bookkeeper-controller](.codex/agents/bookkeeper-controller.toml) | Fee reconciliation, reversals, refunds, and approval controls |
| [technical-writer](.codex/agents/technical-writer.toml) | Setup instructions, API references, and staff guides |
| [senior-project-manager](.codex/agents/senior-project-manager.toml) | SRS implementation phases and acceptance criteria |
| [devops-automator](.codex/agents/devops-automator.toml) | CI, environment setup, migrations, and releases |
| [ai-engineer](.codex/agents/ai-engineer.toml) | Planned AI and School Intelligence features |
