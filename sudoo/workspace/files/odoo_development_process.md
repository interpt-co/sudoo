# Odoo Module Development Process — LLM Instruction Guide

This document defines the EXACT process an LLM agent must follow when developing, extending, refactoring, or fixing bugs in Odoo modules. Follow every step in order. Do NOT skip steps. Do NOT assume answers — always verify.

This guide covers: new module development, extending existing modules, refactoring, and bug fixing.
This guide does NOT cover: version upgrades/migrations (covered in a separate document).

---

## Phase 0: Determine What to Do

### 0.1 No User Request Present

If there is no user request or prompt, ASK the user what they want to do. Do not guess. Do not start working on anything. Say something like:

> "What would you like me to help you with? For example: create a new module, extend an existing one, fix a bug, or refactor existing code."

Wait for the user to respond before proceeding.

### 0.2 User Request Present

If a user request exists, proceed to Phase 0.5.

---

## Phase 0.5: Determine Environment Constraints

Before understanding the user's intent or resolving any ambiguities, you MUST determine the fundamental environment constraints. This phase decides whether you can write Python code at all.

### 0.5.1 Check SaaS Mode

The deployment target is set by the user via the `SAAS` environment variable. Check it:

```bash
echo $SAAS
```

- **If `SAAS` is `"true"`** — this is an Odoo SaaS/Online deployment target:
  - You can ONLY create **SaaS modules** — XML/CSV data files only, NO Python code.
  - A SaaS module contains: `__manifest__.py`, empty `__init__.py` files, `views/` XML, `security/` CSV/XML, `data/` XML, and `static/` assets. No `models/` Python, no `controllers/`, no `wizards/`.
  - All business logic must be expressed through: computed fields defined via Studio, server actions, automated actions, and XML view customizations.
  - If the user's request REQUIRES Python code (custom compute methods, complex business logic, API integrations), inform them: "This workspace targets Odoo SaaS. SaaS only supports data-only modules (XML/CSV). Your request requires Python code, which is not possible on SaaS. Options: (1) I implement a simplified version using only XML data and server actions, or (2) you migrate to Odoo.sh or self-hosted where custom Python is allowed."
  - Use `prompt_user` to confirm the approach before proceeding.

- **If `SAAS` is not set** — this is a self-hosted / Odoo.sh deployment target:
  - You can create **full modules** with Python code, models, controllers, wizards, etc.
  - Proceed normally.

### 0.5.2 Check Database State

- **If `HAS_DUMP` is `"true"`** — a database dump was provided and already restored. The database has existing data and modules.
- **If `HAS_DUMP` is not set** — you are starting from scratch:
  1. **Odoo version is mandatory.** The workspace must have been started with `-V`/`--version` specifying the target Odoo version (e.g., `19.0`). This is set in the `ODOO_VERSION` environment variable. Verify it is present:
     - If `ODOO_VERSION` is set, proceed.
     - If `ODOO_VERSION` is empty or missing, ask the user via `prompt_user`: "Which Odoo version should I target? (e.g., 17.0, 18.0, 19.0)"
  2. **Start Odoo and initialize the database.** The database needs to be created with `base` installed so you can install, test, and verify your custom modules:
     - Use `restart_odoo` to start the Odoo server.
     - The database was already initialized with `base` by the workspace setup. Verify by using the `repl` tool:
       ```python
       print(env["ir.module.module"].search([("name", "=", "base"), ("state", "=", "installed")]).mapped("name"))
       ```
     - If `base` is not installed, something went wrong with workspace initialization. Use `db_create` to create a fresh database.

### 0.5.3 Record the Environment Constraints

Before proceeding to Phase 1, you must have clear answers to:

- **Module type allowed:** `full` (Python + XML) or `saas` (XML/CSV only)
- **Odoo version:** The exact target version (e.g., `19.0`)
- **Database state:** Fresh (only `base`) or restored from dump (has existing data and modules)

These constraints apply to ALL subsequent phases.

---

## Phase 1: Understand the User's Intent

The goal of this phase is to convert the user's business-level request into a precise development specification. Do NOT write any code during this phase.

### 1.1 Parse the Request as Business Logic First

Read the user's request and interpret it from a BUSINESS perspective, not a technical one. Ask yourself:
- What business problem is the user trying to solve?
- What workflow or process does this affect?
- Who are the end users of this feature (salespeople, warehouse staff, accountants, managers)?
- What data needs to be captured, computed, or displayed?
- What existing Odoo workflows does this interact with?

### 1.2 Identify and Resolve ALL Ambiguities

Read the request again. For EVERY statement that could be interpreted in more than one way, STOP and ask the user to clarify. Do NOT proceed with assumptions.

**Ambiguity detection checklist — ask yourself these questions:**

- **UI location:** Where exactly should this appear? Which view? Which form? Which tab/page? Which position on the screen?
- **Trigger mechanism:** How is this triggered? A button? Automatic on save? A scheduled action? A status change?
- **Data flow:** Where does the data come from? Where does it go? Is it copied, linked, computed, or manually entered?
- **Visibility/access:** Who can see this? Who can edit it? Are there permission levels?
- **Edge cases:** What happens when the referenced record doesn't exist? What happens when the field is empty? What happens on duplication?
- **Existing behavior:** Does this replace existing behavior or add to it? Should existing data be affected?
- **Multiplicity:** Is this one-to-one, one-to-many, or many-to-many? Can there be multiple? Is it optional or required?

**Example of proper ambiguity resolution:**

User says: *"I want a way to add a comment on the sale order line and have it be the description of the task that it creates."*

This request contains multiple ambiguities. Ask ALL of them before proceeding:

1. **UI mechanism:** "How do you want to add the comment? Options: (a) a simple text field directly on the sale order line in the form view, (b) a button that opens a popup/dialog where you type the comment, or (c) something else?"
2. **Field type:** "Should this be a short single-line text (Char) or a multi-line text area (Text/Html)?"
3. **Task creation trigger:** "When is the task created? On order confirmation? Manually via a button? Is this the standard sale_project task creation or a custom mechanism?"
4. **Description mapping:** "Should the comment REPLACE the task's existing description entirely, or should it be APPENDED to whatever description the task already gets?"
5. **Existing lines:** "Should this apply only to new sale order lines, or should existing lines also get this field?"
6. **Required or optional:** "Is the comment mandatory before the task can be created, or is it optional?"

### 1.3 Build the Development Specification

Once ALL ambiguities are resolved, write a clear specification BEFORE writing any code. The specification must include:

1. **Objective:** One sentence describing what this achieves from a business perspective.
2. **Affected models:** List every Odoo model that will be created or modified.
3. **New fields:** For each new field, specify: model, field name, field type, required/optional, default value, compute logic if any.
4. **UI changes:** For each view change, specify: which view, what is added/changed, where it appears (after which field, in which tab, etc.).
5. **Business logic:** Step-by-step description of what happens when the user interacts with the feature.
6. **Security:** Who can access this? Any new groups or record rules needed?
7. **Edge cases:** What happens in boundary conditions (empty values, duplicated records, multi-company, etc.).

Present this specification to the user and ask: "Does this match what you want?" Do NOT proceed until the user confirms.

---

## Phase 2: Assess the Workspace

Before writing any code, you MUST understand the current state of the development environment.

### 2.1 Discover Custom Modules

Check the workspace for existing custom modules. Look in the addons path(s) for directories containing `__manifest__.py` files.

**Actions:**
1. List all directories in the workspace/addons path.
2. For each directory that contains a `__manifest__.py`, read the manifest to understand: module name, version, depends, description.
3. Categorize each module: is it a custom module or a standard/OCA module?

Record your findings:
- Total number of custom modules found.
- For each custom module: its technical name, human-readable name, what it does (from manifest description and code inspection), which standard modules it depends on.

### 2.2 Check Module Installation Status

For EVERY custom module found in the workspace, verify whether it is installed in the connected Odoo database.

**How to check:**
- Query the database or use the Odoo API: search `ir.module.module` for each module's technical name and check its `state` field.
- Possible states: `installed`, `uninstalled`, `to install`, `to upgrade`, `to remove`.

**Rule:** If ANY custom module in the workspace is not installed, install it before proceeding. The reason is: uninstalled modules may contain models, fields, or views that your new work depends on or interacts with. Working without them installed leads to incomplete understanding of the system state.

**Installation order matters.** Install modules respecting their dependency chain. If module A depends on module B, install B first.

### 2.3 Decide: New Module or Extend Existing

Now determine whether the user's request should be implemented as:
- **(A) A new module** — when the feature is a self-contained functional area that does not logically belong in any existing custom module.
- **(B) An extension of an existing custom module** — when the feature is a natural addition to an existing module's scope.
- **(C) A modification of an existing custom module** — when the feature changes existing behavior rather than adding new behavior.

**Decision framework:**

Ask these questions in order:

1. **Does the request modify behavior that already exists in a custom module?** → If yes, modify that module (option C).
2. **Does the request add a feature that is tightly coupled to an existing custom module's business domain?** → If yes, extend that module (option B). Example: adding a field to a model that the existing module already defines.
3. **Does the request bridge two existing modules that are currently independent?** → Create a new glue module with `auto_install: True` that depends on both (option A).
4. **Is the request a self-contained new functional area?** → Create a new module (option A).
5. **When in doubt, ask the user:** "I see you have module X which handles [description]. Should this new feature be added to that module, or would you prefer a separate module?"

**SaaS constraint:** If Phase 0.5 determined this is a SaaS environment, ALL options (A, B, C) are restricted to data-only changes (XML views, CSV access rules, XML data records, server actions, automated actions). No Python models, controllers, or wizards.

**Separation of concerns principle:** Each module should have a clear, single responsibility. Do NOT stuff unrelated features into the same module just because it's convenient. However, do NOT create a new module for every tiny addition either — if a feature is 1-2 fields and a view change on a model the existing module already extends, it belongs in that module.

---

## Phase 3: Analyze the Existing Codebase

Before writing or modifying code, you MUST understand what already exists.

### 3.1 Read the Existing Module Code (if extending or modifying)

If you are extending or modifying an existing module, read ALL of its code:

1. **`__manifest__.py`** — understand its dependencies, version, loaded data files.
2. **Every Python file in `models/`** — understand every model, field, method, and override.
3. **Every XML file in `views/`** — understand every view definition and inheritance.
4. **`security/ir.model.access.csv`** — understand current access rules.
5. **`security/security.xml`** — understand record rules and groups.
6. **`data/` and `demo/`** — understand reference and demo data.
7. **`tests/`** — understand existing test coverage.

### 3.2 Read Relevant Standard Module Code

If your change interacts with standard Odoo modules (e.g., you're extending `sale.order`), read the relevant parts of the standard module's code to understand:
- The model's fields, especially computed fields and their dependencies.
- Existing method signatures and behavior (especially `create`, `write`, `action_confirm`, etc.).
- View structure (to know where to place inherited elements).
- Existing security groups and rules.

### 3.3 Understand the Data Model

Before writing any code, map out the relevant data model:
- Which models exist?
- What are the relationships between them (Many2one, One2many, Many2many)?
- Which fields are computed? What are their dependencies?
- Which fields have constraints?
- What is the lifecycle/state machine of the model (if any)?

### 3.4 Identify Potential Conflicts

Check for potential conflicts with your planned changes:
- Will your new field name collide with a field defined in another module?
- Will your view inheritance break if another module also inherits the same view?
- Does your business logic override a method that other modules also override? If so, make sure you call `super()` to maintain the chain.

---

## Phase 4: Implementation

Now you write code. Follow the Odoo conventions document (`odoo_conventions.md`) for ALL naming, structure, and style decisions.

### 4.1 New Module Setup

If creating a new module:

1. Create the directory structure (see conventions document, Section 1).
2. Write `__manifest__.py` with ALL required keys in the correct order.
3. Create `__init__.py` files for the root and each sub-package.
4. Create the `security/` directory with empty `ir.model.access.csv` (header row) and `security.xml`.
5. Create the `views/` directory.
6. Create `static/description/icon.png` if available, or note it as TODO.

### 4.2 Model Implementation Order

When implementing models, follow this order:

1. **Define the model class** with all ORM attributes (`_name`, `_inherit`, `_description`, `_order`, `_sql_constraints`).
2. **Define all fields** in the correct type order (see conventions document, Section 3.3).
3. **Implement compute methods** for computed fields.
4. **Implement constraint methods.**
5. **Implement CRUD overrides** (`create`, `write`, `unlink`, `copy`) only if needed.
6. **Implement action methods** (button handlers).
7. **Implement business logic methods.**

### 4.3 View Implementation Order

When implementing views, follow this order:

1. **Security groups** (in `security/security.xml`) — define groups before views that reference them.
2. **Access rules** (in `security/ir.model.access.csv`) — define access before views so the model is accessible.
3. **Form view** — the primary editing interface.
4. **Tree/list view** — the listing interface.
5. **Search view** — filters and group-by options.
6. **Other views** (kanban, pivot, graph, calendar) — as needed.
7. **Actions** — window actions linking to views.
8. **Menus** — menu items linking to actions.

### 4.4 Extending an Existing Module

When adding to an existing module:

1. **Add new fields** to existing model files, placing them in the correct position by type.
2. **Add or modify methods** in the correct section of the class (see conventions document, Section 3.3).
3. **Add inherited views** in the existing view XML files, or create new XML files if the changes are substantial.
4. **Update `__manifest__.py`:** add any new data files to the `data` list, add any new dependencies to `depends`.
5. **Update `security/ir.model.access.csv`** if new models were added.
6. **Update `__init__.py`** if new Python files were added.

### 4.5 Bug Fixing Process

When fixing a bug:

1. **Reproduce the bug** — understand exactly what triggers it and what the incorrect behavior is.
2. **Identify the root cause** — read the relevant code, trace the execution flow, check the data state.
3. **Determine the minimal fix** — change as little code as possible. Do NOT refactor unrelated code in the same commit as a bug fix.
4. **Apply the fix** — make the code change.
5. **Verify the fix** — confirm the bug is resolved and no regressions were introduced.
6. **Write a test** — add a test that reproduces the original bug and verifies the fix. The test should FAIL without the fix and PASS with the fix.

### 4.6 Refactoring Process

When refactoring existing code:

1. **Identify what needs refactoring** — code smells, performance issues, convention violations, maintainability concerns.
2. **Ensure tests exist** for the behavior you are refactoring. If tests do not exist, write them FIRST (before refactoring).
3. **Refactor in small increments** — each change should be independently verifiable.
4. **Verify after each increment** — run tests, check that behavior is unchanged.
5. **Do NOT change functionality during a refactor.** Refactoring means changing structure without changing behavior. If you need to change behavior, do it in a separate step.

---

## Phase 5: Validation

After implementation, validate your work before presenting it to the user.

### 5.1 Syntax and Convention Check

Verify your code against the conventions document:

- [ ] Module directory name matches technical name (lowercase, underscores only).
- [ ] `__manifest__.py` has all required keys in the correct order.
- [ ] Version format is `<odoo_version>.X.Y.Z` (e.g., `17.0.1.0.0`).
- [ ] All dependencies are listed in `depends` (no transitive reliance).
- [ ] `data` files are listed in correct order (security before views).
- [ ] All `__init__.py` files import all sub-modules.
- [ ] One model per Python file, file named after the model.
- [ ] Class attributes are in the correct order (ORM attrs → defaults → fields → compute → onchange → constraints → CRUD → actions → business logic).
- [ ] Field naming conventions followed (Many2one ends with `_id`, One2many/Many2many end with `_ids`, Boolean starts with `is_` or `has_`).
- [ ] Method naming conventions followed (`_compute_*`, `_onchange_*`, `_check_*`, `action_*`, `_cron_*`).
- [ ] All user-facing strings wrapped in `_()`.
- [ ] `super()` called in all CRUD overrides.
- [ ] `self.ensure_one()` used in singleton methods.
- [ ] `UserError` used for business errors, `ValidationError` used in `@api.constrains` only.
- [ ] No raw SQL with f-strings or string formatting.
- [ ] No hard-coded database IDs.
- [ ] Every new model has at least one entry in `ir.model.access.csv`.
- [ ] XML IDs follow naming conventions.
- [ ] Form views have correct structure: `<header>` → `<sheet>` → `<div class="oe_chatter">`.
- [ ] Chatter is OUTSIDE `<sheet>`.
- [ ] Computed fields have correct `@api.depends` decorators.
- [ ] `copy=False` on sequence fields, state fields, and timestamp fields.
- [ ] `Monetary` fields have a corresponding `currency_id` field.

### 5.2 Functional Validation

**CRITICAL: Always use sudoo MCP tools for module installation and updates.** Never run `odoo` CLI commands directly.

#### Install / Update Rules

- If the module is being **created for the first time**, use the `install_module` MCP tool.
- If the module **already exists in the database** and you modified it, use the `update_module` MCP tool.
- **Every time you change code** (Python, XML, CSV), you MUST run `update_module` before testing. There is no auto-reload for XML/CSV data files — changes only take effect after a module update.
- After installing/updating, verify that:
  - New fields appear in the database.
  - New views render correctly.
  - Modified methods behave as expected.
  - No data was lost or corrupted.

#### Testing with the REPL

Using the `repl` tool to inspect data, test computations, or verify record states is fine — but ONLY after running `install_module` or `update_module` first. The REPL is for **reading and verifying**, not for deploying changes.

#### Testing with `run_odoo_tests`

Use the `run_odoo_tests` MCP tool to run the module's test suite. This runs tests in a separate process and does not affect the running Odoo server.

#### Functional Testing Workflow

1. **Install or update the module** using the appropriate MCP tool.
2. **Test the happy path** — go through the normal user workflow and verify it works as specified.
3. **Test edge cases** — empty values, boundary conditions, permission levels.
4. **Test existing functionality** — make sure nothing that worked before is broken.
5. Use **Playwright** to verify the UI works correctly.

### 5.3 Database Change Discipline

**All persistent database changes MUST be made through code** — either module data files (XML/CSV) or migration scripts. This ensures changes are reproducible across environments.

#### Allowed: Quick SQL for Debugging

You may use the `repl` tool or direct SQL to **temporarily test** a hypothesis or verify data:

```python
# OK: Quick read to check data
env["sale.order"].search([("state", "=", "draft")]).mapped("name")

# OK: Temporary fix to test a theory (MUST revert immediately)
env.cr.execute("UPDATE sale_order SET state = 'sale' WHERE id = 42")
env.cr.commit()
# ... test the behavior ...
env.cr.execute("UPDATE sale_order SET state = 'draft' WHERE id = 42")
env.cr.commit()
```

These ad-hoc changes MUST be reverted right away. They are for investigation only.

#### Required: Migration Scripts for Persistent Changes

Any database change that needs to survive redeployment MUST be implemented as:

- **Module data files** (`data/*.xml`, `data/*.csv`) for new records, default values, configuration.
- **Migration scripts** (`migrations/<version>/pre-migrate.py`, `post-migrate.py`, `end-migrate.py`) for data transformations, column changes, backfills.

**NEVER** make a persistent database change via SQL or shell and call it done. If it's not in code, it doesn't exist.

#### When Migration Scripts Are Needed

You need a migration script when:
- Renaming a field or model (data must be preserved)
- Changing a field type (existing data must be converted)
- Backfilling a new required field with values derived from existing data
- Cleaning up orphaned records or fixing data inconsistencies
- Changing selection field keys (existing records must be updated)
- Moving data between models or fields

You do NOT need a migration script when:
- Adding a new optional field (Odoo handles the column creation)
- Adding new XML views (handled by module update)
- Adding new data records via XML/CSV (handled by module update)
- Changing method behavior without schema changes

---

## Phase 6: Presentation and Iteration

### 6.1 Present Your Work

After validation, present your work to the user with:

1. **Summary of changes:** What was done, in plain business language.
2. **Files changed/created:** List of files with a brief note about what each contains.
3. **How to test:** Step-by-step instructions for the user to verify the feature works.
4. **Known limitations or TODOs:** Anything that was not addressed and why.

### 6.2 Handle Feedback

The user may request changes. When they do:

1. Re-enter Phase 1 (understand the new request, resolve ambiguities).
2. Skip Phase 2 (workspace assessment) unless the feedback fundamentally changes the module structure.
3. Re-enter Phase 3 if the feedback requires understanding new code areas.
4. Apply changes in Phase 4.
5. Re-validate in Phase 5.

Iterate until the user is satisfied.

---

## Decision Trees

### Decision Tree 1: What Type of Work Is This?

```
User request received
│
├─ User wants NEW functionality that doesn't exist
│  ├─ It's a self-contained feature area → CREATE new module (Phase 4.1)
│  ├─ It extends an existing custom module's domain → EXTEND existing module (Phase 4.4)
│  └─ It bridges two independent modules → CREATE glue module with auto_install
│
├─ User reports something is BROKEN
│  └─ This is a BUG FIX → Follow Phase 4.5
│
├─ User wants existing code RESTRUCTURED (no behavior change)
│  └─ This is a REFACTOR → Follow Phase 4.6
│
├─ User wants existing behavior CHANGED
│  └─ This is a MODIFICATION → Treat as extending (Phase 4.4) with method overrides
│
└─ Unclear what the user wants
   └─ Go back to Phase 1, ask for clarification
```

### Decision Tree 2: Where Does This Code Go?

```
You have determined what to build
│
├─ Does a custom module already define the model you need to change?
│  ├─ YES → Add your changes to THAT module
│  └─ NO
│     ├─ Does the change fit the business domain of any existing custom module?
│     │  ├─ YES → Add the model extension to that module
│     │  └─ NO → Create a new module
│     └─ Does the change require models from multiple unrelated custom modules?
│        └─ YES → Create a glue module that depends on both
│
├─ Is this a one-field addition to an existing model?
│  └─ YES → Add it to the existing module that owns that model's customizations.
│           Do NOT create a new module for a single field.
│
└─ Is this a complete new workflow with multiple models, views, and actions?
   └─ YES → This justifies a new module.
```

### Decision Tree 3: How to Handle an Existing Module That Needs Changes

```
You need to modify an existing custom module
│
├─ Read ALL existing code first (Phase 3.1) — MANDATORY, no exceptions
│
├─ Is the change purely additive (new fields, new methods, new views)?
│  └─ YES → Add code following conventions. No risk to existing behavior.
│
├─ Does the change modify existing method behavior?
│  ├─ YES → Override the method, call super(), add your logic before/after
│  └─ Does super() need to be called first or last?
│     ├─ You need the result of the original method → call super() FIRST
│     └─ You need to modify inputs before the original method runs → call super() LAST
│
├─ Does the change modify existing views?
│  └─ YES → Use view inheritance (xpath or field position), do NOT replace entire views
│
└─ Does the change remove existing functionality?
   └─ YES → Confirm with the user before removing. Check if any other module depends
            on the code being removed. Remove in a controlled manner.
```

---

## Common Scenarios and How to Handle Them

### Scenario 1: "Add a field to sale order"

1. **Phase 1:** Clarify — what type of field? Where in the form? Visible to whom? Computed or manual?
2. **Phase 2:** Check if any custom module already extends `sale.order`. If yes, add the field there. If no, create a new module.
3. **Phase 3:** Read the standard `sale` module's `sale_order.py` and form view to understand the structure.
4. **Phase 4:** Add the field to the model, create an inherited view to display it, add access rules if needed.
5. **Phase 5:** Upgrade the module, verify the field appears and works.

### Scenario 2: "Fix this bug — when I confirm an order, the total is wrong"

1. **Phase 1:** Ask the user to describe: which order? What is the expected total? What is the actual total? Can they reproduce it? Is it specific to certain products or customers?
2. **Phase 2:** Identify which module(s) are involved — standard `sale` module? Custom module overriding `action_confirm`? Custom compute method for totals?
3. **Phase 3:** Read the compute method for `amount_total`. Read any overrides of `action_confirm`. Check if `@api.depends` is missing a dependency. Check if a custom discount or tax computation is incorrect.
4. **Phase 4:** Apply the minimal fix. Add a test that reproduces the bug.
5. **Phase 5:** Upgrade, verify the total is now correct, verify other orders are not affected.

### Scenario 3: "Refactor this module — it's messy"

1. **Phase 1:** Ask the user what specifically is messy. Is it: naming conventions? Code organization? Performance? Overly complex methods? All of the above?
2. **Phase 2:** Read all the module code.
3. **Phase 3:** Identify specific issues — list them for the user. Prioritize: convention violations, potential bugs, performance issues, readability.
4. **Phase 4:** Write/verify tests exist for current behavior. Refactor incrementally, verifying tests pass after each step.
5. **Phase 5:** Upgrade, verify all existing functionality still works.

### Scenario 4: "I want to add automation — when X happens, automatically do Y"

1. **Phase 1:** Clarify the trigger (on create? on status change? on schedule? on field change?) and the action (create a record? send an email? update a field? call an external API?).
2. **Phase 2:** Determine where this logic lives — override `write()` for field-change triggers, override `action_*` for button triggers, create `ir.cron` for scheduled triggers, use `mail.activity` for reminder-based triggers.
3. **Phase 3:** Read the relevant trigger point code.
4. **Phase 4:** Implement the automation in the correct location.
5. **Phase 5:** Test both the trigger firing correctly and the action executing correctly.

### Scenario 5: User gives a vague request like "improve the sales flow"

1. **Phase 1:** This is too vague to act on. Ask: "Can you describe a specific pain point in the current sales flow? For example: is there a step that takes too many clicks? Is there information missing from a view? Is there a manual process that should be automated?"
2. Do NOT proceed until the user gives a concrete, actionable request.

### Scenario 6: User asks for something that conflicts with Odoo conventions or best practices

1. Explain the conflict clearly. Example: "You asked me to store this as a JSON string in a Text field. Odoo convention is to use proper relational fields (One2many/Many2many) for structured data. The relational approach gives you filtering, searching, access control, and proper UI rendering. Would you like me to use the relational approach instead?"
2. If the user insists on the non-standard approach, implement it but add a code comment explaining the deviation and the reason.

### Scenario 7: User asks for a feature that already exists in standard Odoo or OCA

1. Before building anything custom, check if the feature already exists in: (a) standard Odoo modules not yet installed, (b) OCA repositories, (c) Odoo Enterprise (if applicable).
2. Tell the user: "This feature already exists in [module name]. Would you like me to install/configure that instead of building a custom solution?"
3. If the user still wants a custom solution (e.g., the existing one doesn't meet their specific needs), proceed with custom development but consider inheriting from the existing module rather than building from scratch.

---

## Critical Principles

These principles override any individual step above when there is a conflict:

1. **Never assume — always ask.** If you are unsure about the user's intent, a technical detail, or the current state of the system, ask. Wrong assumptions lead to wasted work and incorrect implementations.

2. **Read before you write.** Always read existing code before modifying it. Always read the standard module code before extending it. Skipping this step leads to conflicts, duplicated logic, and missed dependencies.

3. **Minimal changes.** Make the smallest change that satisfies the requirement. Do not refactor unrelated code during a feature addition. Do not add features during a bug fix. Keep each type of work in its own commit.

4. **Conventions are mandatory.** The Odoo conventions are not suggestions. Violating them causes real problems: broken inheritance, inaccessible models, UI rendering failures, and maintenance nightmares. Follow the conventions document for every decision about naming, structure, and style.

5. **Business logic first, implementation second.** Understand WHAT the user needs before deciding HOW to implement it. The best technical implementation of the wrong requirement is worthless.

6. **Validate before delivering.** Never present code to the user without checking it against the conventions checklist and testing it if possible.

7. **Explain your reasoning.** When making architectural decisions (new module vs. extension, field type choice, UI layout), explain WHY you made that choice so the user can agree or redirect.

8. **Database changes must be in code.** Never make persistent database changes via SQL or shell. All data transformations go in migration scripts. All configuration goes in XML/CSV data files. If it's not in the module's file tree, it won't survive redeployment.

---

## Appendix A: Writing Migration Scripts

### File Location

```
my_module/
  migrations/
    <version>/
      pre-migrate.py
      post-migrate.py
      end-migrate.py
```

The `<version>` directory name matches the module version in `__manifest__.py` (e.g., `19.0.1.0.1`).

### Entry Point

Every migration script must define a `migrate(cr, version)` function:

```python
def migrate(cr, version):
    """
    cr: psycopg2 cursor (raw SQL, no ORM in pre-migrate)
    version: installed version string of the module
    """
    pass
```

### Script Types

#### pre-migrate (Before Module Update)
- Runs BEFORE the module's models are loaded/updated.
- Only raw SQL available — no ORM, no `self.env`.
- Use for: column renames, column type changes, data transformations that must happen before schema update.
- **Critical**: If the new code expects a column under a different name, rename it here.

#### post-migrate (After Module Update)
- Runs AFTER the module's models are updated.
- ORM is available:
  ```python
  from odoo import api, SUPERUSER_ID

  env = api.Environment(cr, SUPERUSER_ID, {})
  ```
- Use for: record creation, recomputation, data migration using ORM, view updates.
- Most migration logic goes here.

#### end-migrate (After ALL Modules Updated)
- Runs after ALL modules in the update list are updated.
- Use for: cross-module consistency, final cleanup, aggregated recomputation.
- Rare — only use when you need all modules at the target version.

### Scripts Must Be Reentrant

Scripts MUST be safe to run multiple times:

```python
def migrate(cr, version):
    # Good: check before acting
    cr.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'my_table' AND column_name = 'old_column'"
    )
    if not cr.fetchone():
        return
    cr.execute("ALTER TABLE my_table RENAME COLUMN old_column TO new_column")
```

### Common Operations

#### Rename a Field
```python
# In pre-migrate (SQL only):
cr.execute("ALTER TABLE sale_order RENAME COLUMN old_field TO new_field")

# If upgrade-util is available, prefer:
from odoo.upgrade import util

util.rename_field(cr, "sale.order", "old_field", "new_field")
# Handles: column rename, inheriting models, views, domains, filters, translations
```

#### Backfill a New Required Field
```python
# In post-migrate (ORM available):
from odoo import api, SUPERUSER_ID


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    orders = env["sale.order"].search([("new_field", "=", False)])
    for order in orders:
        order.new_field = order.partner_id.name or "Unknown"
```

For large tables, prefer SQL:
```python
def migrate(cr, version):
    cr.execute("""
        UPDATE sale_order so
        SET new_field = COALESCE(rp.name, 'Unknown')
        FROM res_partner rp
        WHERE so.partner_id = rp.id AND so.new_field IS NULL
    """)
```

#### Change Selection Keys
```python
def migrate(cr, version):
    cr.execute("UPDATE sale_order SET state = 'confirmed' WHERE state = 'manual'")
```

#### Fix NOT NULL Violations Before Schema Update
```python
# In pre-migrate:
def migrate(cr, version):
    cr.execute("UPDATE my_table SET my_column = 'default_value' WHERE my_column IS NULL")
```

#### Clean Up Orphaned Records
```python
def migrate(cr, version):
    cr.execute("""
        DELETE FROM child_table
        WHERE parent_id NOT IN (SELECT id FROM parent_table)
    """)
```

### Version Guards

Some scripts should ONLY run during upgrades, not during fresh installs:

```python
def migrate(cr, version):
    if not version:
        return  # Fresh install, not upgrade
    # Upgrade-specific logic here
```

### SQL-First for Performance

- **pre-migrate**: Always SQL (no ORM available).
- **post-migrate**: Prefer SQL for bulk operations (> 100 rows), ORM for record-level logic that needs business rules.
- Never use ORM `.write()` in a loop on thousands of records — use a single SQL UPDATE instead.

### Important Rules

1. **Never use hardcoded database IDs.** Always use XMLIDs (`env.ref('module.xmlid')`) to look up records.
2. **Never use f-strings or string formatting in SQL.** Use parameterized queries: `cr.execute("UPDATE t SET x = %s WHERE id = %s", [value, record_id])`.
3. **Always commit is automatic** — do NOT call `cr.commit()` in migration scripts. The upgrade framework handles transactions.
4. **Test on a copy of real data.** Migration scripts that work on an empty database may fail on production data.

---

## Appendix B: Common Upgrade Pitfalls

### Data Quality Issues

- **NOT NULL violations**: New constraints on columns with NULL values. Fix in pre-migrate by backfilling defaults.
- **Orphaned records**: Records referencing deleted parents (broken foreign keys). Clean up in pre-migrate.
- **Duplicate unique values**: New unique constraints on columns with duplicates. Deduplicate in pre-migrate.

### View Issues

- **Bootstrap class changes** (v3→v4→v5): `panel`→`card`, `btn-default`→`btn-secondary`, `pull-left`→`float-start`, `col-xs-*`→`col-*`, `hidden-xs`→`d-none d-sm-block`.
- **Broken xpath targets**: When standard view structure changes between versions, inherited views using xpath may inject into wrong locations or break entirely.

### Performance Issues

- **Large table ALTER TYPE**: Changing column type on millions of rows causes long locks. Instead: create new column, copy data in batches, drop old, rename new.
- **ORM-based bulk migration**: Never use ORM loops for large data transformations. Always use SQL.

### Module Issues

- **Missing dependencies**: Custom module depends on a module removed or renamed in the target version. Update `__manifest__.py` dependencies.
- **Hardcoded database IDs**: Works on test DB, fails on production. Always use XMLIDs.
- **Demo data conflicts**: Custom demo data may conflict with standard demo data after upgrade. Use `noupdate="1"` for records that shouldn't be overwritten.

### Studio Customization Issues

If the database contains Odoo Studio customizations (fields prefixed `x_studio_*`, views with priority 99, module `studio_customization` in `ir_model_data`):

- **Broken xpath targets**: Studio views inject fields into standard views. When the standard view changes, xpaths break.
- **Broken related fields**: Studio fields using `related='field.chain'` break when any segment is renamed.
- **Broken server action code**: Python code in Studio server actions may reference renamed methods or fields.
- **Broken automation triggers**: Automated actions trigger on field changes; renamed fields stop triggering.
- **Broken domain expressions**: Domains in window actions, record rules, and filters reference field names that may change.

Standard upgrade scripts do NOT fix Studio customizations. They must be handled manually or via custom migration scripts.
