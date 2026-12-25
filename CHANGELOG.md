# Changelog

## Unreleased

### Fixed
- The setup texts lead to the page where a Sudoo Cloud token is made, https://sudoo.io/agents. The old address did not open.
- `odoo_view` and the XPath checks work on the screen that Odoo really shows. Every change of an inherited view counts (not only the first), changes to QWeb templates are applied, separate copies (`mode="primary"`) and views that are switched off no longer change the original, and long templates such as the invoice are complete.
- Changes land in the same place and in the same order as in Odoo: anchors by any attribute, `position="move"`, `$0`, `mode="inner"`, priorities written as `eval`, and the files of the manifest in their order.
- XPaths with Odoo's `hasclass()` are no longer called invalid.
- The default form of a model is the one that Odoo opens, for example `base.view_partner_form` for `res.partner`.
- `view_type` `list` and `tree` mean the same in every version, and when a model has no view of a type the answer lists what it has.
- Modules are ordered as in Odoo, so `odoo_method` shows the override that wins last.
- Two programs that download the same snapshot at the same moment no longer disturb each other.
- `odoo_check_module` really validates list, search, calendar, pivot, graph and activity views with Odoo's RelaxNG schemas, also after a change to a standard view. Before, no schema could be loaded and the report still counted them.
- `odoo_check_module` tests every change of a view (also the short form such as `<field name="..." position="after">` and changes to QWeb templates), and looks up field names in views, records and decorators, including paths such as `order_line.tax_ids`.
- `odoo_check_module` knows what the module itself adds, what another custom module in the same folder adds, and which Odoo modules `depends` really installs. A place, field or model from a module that is not in `depends` is reported with the module to add: the one that needs the fewest other modules, for a field of a mixin the module that uses the mixin, or another custom module in the same folder.
- `odoo_check_module` reports records, data files, relational fields and window actions of a model that is not installed, changes to a view that name another model than the view (Odoo never shows them), and changes that find their place by a translated text such as `string` (Odoo refuses them).
- `odoo_check_module` accepts a field that a module points to another model, `_inherit` written as an expression, changes to the view that Odoo creates for a `website.page` record, a view of another model that the module opens by its id, `__init__.py` and helper files in `migrations/`, and data files in `static/`. A change to a view that is switched off, such as an option of the web shop, is tested as if it were on.
- `odoo_check_module` knows when it cannot read something: a file that is encrypted, compiled, broken or not there, in the module or in a custom module it depends on. The report names these files, and what they could define is a warning instead of a critical finding. So is what a module brings that Odoo installs by itself only for companies in some countries, with the countries, and what was made with Studio.
- `odoo_check_module` accepts fields that a module gives to every model (`_inherit = "base"`), a removed field that the module adds again, and user groups from a `res.groups.csv`.
- The old name `groups_id` in Python code is critical only where the code says that it is about users, menus, views or actions, with the right line (also `self.env.user.groups_id`, which was not found before). Elsewhere it is a warning, and the column name of a Many2many or a migration script is no longer reported. Other renamed fields, such as `tax_id` of `sale.order.line`, are found the same way.
- `odoo_check_module` reports data and access files that the manifest does not list, and models and wizards without access rights. An access file may stand before a groups file that it does not need.
- Version rules: `_sql_constraints` is ignored since 19.0 (critical), `kanban-box` still works in 18.0 (warning) and is gone in 19.0, `groups_id` became `group_ids` on menus, views and actions too, and `odoo.osv` is no longer mentioned before 19.0, where its replacement does not exist. A `create()` without `@api.model_create_multi` is critical only where it fails.
- Access rights, record rules and actions of models with an underscore in their name (such as `l10n_latam.document.type`) are found under the real name.
- The view that Odoo creates for a web page (`website.contactus_thanks_ir_ui_view`) is in the index.
- Relational fields of `res.partner` written with a type annotation (18.0 and later), models outside `models/`, `wizard/` and `report/`, and what a field with `delegate=True` brings along are in the index.
- The command that MCP clients take from the MCP Registry starts the server. `sudoo mcp` is new and does the same as `sudoo-mcp`.
- `odoo_search` finds a name by any part of it, with or without the module (`view_picking_form`, `picking`, `sale.order.action_confirm`), and puts the closest name first. It says when there are more hits, and an unknown `kind` is an error instead of "no matches". `module` finds everything that a module defines or adds to (`stock.picking` in `stock` and in `delivery`), and a name that exists only outside the given `kind` or `module` is shown with its place instead of "no matches".
- `odoo_model` and `odoo_security` keep the access rights of a model apart from those of models with a similar name, and list all of them.
- Nothing is cut without a word. Long methods, screens, field and method lists come in parts (`part=2`), and `odoo_view` with an `xpath` shows the matching elements with everything in them. `odoo_search`, `odoo_frontend` and `odoo_artifacts` say when there are more hits. Snapshots hold the complete text of every method.
- `odoo_diff` says first when a model or view is gone, new or unknown, shows what changed about a field (type, linked model, compute, stored, required, readonly, domain, values), and says what it does not compare. A field or method that the model still has from another model (`mail.thread`, `hr.version`, or `base` for every model) is not called removed. `filter_text` limits it to some names. What older snapshot data does not hold, such as a compute written as code, is named as not compared and not shown as a change.
- `odoo_model` shows what a model inherits from mixins and through `_inherits`, and the fields that every model has (`id`, `create_date`, ...), each with the model it comes from. `product.product` has `categ_id`, every mail model has `message_ids`.
- `odoo_method` finds methods of a mixin of a mixin, of `base` and of Odoo's own code (`create`, `search`), and lists all definitions in the order in which Odoo really calls them. A second class of the same module no longer replaces the first one.
- A module that changes a detail of a field no longer hides the rest of it: the linked model, the compute method, required and all values stay (`selection_add` included), and the answer names the modules that change the field.
- The values of a selection field include those that other modules add with `selection_add`, in `odoo_model` and `odoo_diff`. Values that are set by code are not left out without a word: the known ones stay, and the answer names the code.
- Warnings are matched on whole words, also in the plural ("sql constraints", "domains") or in a dotted name (`product.template.detailed_type`, `Command.create`), and leave out rules about other models. Every guide topic in the README works, in the singular and in the plural.
- `odoo_search_source` searches text with special characters as it is (`def action_confirm(`, `-> str`), says when an expression is not valid, the search failed or lines were left out, works when the source folder is a link, and names the real reason when there is no source folder. Other answers name it only where it can be used.
- User groups, record rules, actions and menus keep what the original module says when another module changes a part of them, and the answer names who changed what. With `installed_modules` only the changes of these modules count.
- `odoo_security` and `odoo_model` say for which actions a record rule counts, know access rights that are written as XML records, and mark the ones that are switched off.
- An access right that another module changes says so. In 20.0 a record without a group is shown as a limit for everyone and no longer as a permission, and a permission with a domain says that it is only for some records. Groups that are linked with `implied_by_ids` (19.0 and later) and rules in a CSV file (16.0 and 17.0) are read. `odoo_check_module` counts only a record with a group as an access right in 20.0.
- Routes of controllers that extend another controller are found, for example `/shop` and `/my/orders`. A handler that only changes another one shows the address, type and access that it keeps. The pages of mail, discuss and live chat in 20.0 (`@mail_route`) are there, and so are addresses that a loop or a function makes, such as `/events`.
- `odoo_frontend` lists all settings (props) that a component declares and says which can be left out, in every way that Odoo 16.0 to 20.0 writes them. In 20.0 that includes the ones declared one by one (`menuRef = useProps.static("menuRef", ...)`). A list that comes from another file is named (`...standardFieldProps`), and so is the parent when it can take more. It no longer mixes in the next class of the file.
- `odoo_guide` gives only advice that is right for the version you ask for. Before, 16.0 got rules of newer versions such as `<list>` and `patch()` with two arguments, and 20.0 was told to write `ir.model.access.csv`.
- For Odoo 20.0 the guide teaches OWL 3. The code it taught before (`useState`, `static props`) does not open in 20.0.
- The change lists are checked against real Odoo: every renamed or removed model, field and module. Wrong entries are gone, for example that `sale_subscription` was merged into `sale`, and `quantity_done` leads to `quantity`.
- A module that Odoo renamed or merged leads to its new name, for example `membership` to `partnership` and `payment_ogone` to `payment_worldline`. Before, such modules were called gone.
- An upgrade over several versions is right at its end: a new name that a later version removed is no longer advised, and a field that is there again is not called removed.
- The upgrade tools and `sudoo kb show` name every step that has no change list, and say when the two versions could not be compared. They no longer call a module compatible.
- `sudoo migrate analyze` and the upgrade plan look for every known change in the Python, XML, JavaScript and CSV files of the module and name the file and line, for example `ir.model.access.csv`, `@api.returns` or `publicWidget`. Modules in `depends` that are gone are part of it. A field is only reported where it is the field that changed, and no longer because its name is a part of another text.
- `sudoo migrate generate` no longer writes SQL that renames columns of Odoo itself or replaces text in stored views. Both could stop an upgrade.
- An upgrade from 16.0 to 17.0 is no longer told to use `<list>`.
- `odoo_check_module` refuses components written for OWL 2 in a module for 20.0: `useState`, `useRef`, `static props`, `t-slot`, and `state.` or `props.` without `this.` in a template. Its advice comes from the same change lists as the guide, so both say the same.
- `odoo_check_module` says what became of a module in `depends` that Odoo renamed or dropped.
- `odoo_check_module` reports code that a version removed also where a module would not even load: `@api.returns`, `odoo.registry()`, `SavepointCase`, `toggle_active()`, `registry.clear_cache()`, `useService("rpc")` and the others from the change lists. For 16.0 and 17.0 it advises the calls that these versions have.

### Added
- The change list from Odoo 19.0 to 20.0.
- `odoo_diff` says what replaced a model or field that is gone, when the change lists know it.
- "Not found" answers from a Community snapshot say that Enterprise and custom modules are not covered, also when a filter, a route, a view type or one side of a comparison finds nothing. Every answer names the edition it is about. In `odoo_check_module` everything that such a module could bring along is a warning that says so, never a critical finding.

### Changed
- `sudoo kb update --from ... --to ...` is gone. It wrote lists that were guessed from the source, left out the `base` module, and presented the guesses as facts. Lists that it wrote before are no longer read. Compare two versions with `odoo_diff`. Your own list still goes in with `sudoo kb update --file`; add it again, because it has a new place.
- The benchmark table in the README counts ten tasks. Two are left out until they have been run again, because one asked for a file that Odoo 20.0 does not have and the other accepted a screen that did not open.
- New snapshot data (revision 2, release `snapshots-v4-r2`). An older file with Community data is replaced automatically on first use. Older files keep working, and data built with Enterprise is never replaced: build it again with `sudoo snapshot build-v4`.
- `sudoo snapshot pull` says when it could only get older data. `--require-current` makes it fail then, and the Docker image is built that way.
- The Sudoo Cloud plans and the Odoo.sh comparison are read from one file, `sudoo/mcp/plan_catalog.json`. The comparison is now worked out from the public Odoo.sh list prices for the same workers, storage and staging branches: 139, 282 and 580 EUR a month.
- Every Sudoo Cloud price says that VAT is excluded.

## 1.1.1 - 2026-12-22

### Fixed
- `sudoo_cloud_info` no longer says that plans include AI credits. Sudoo Cloud plans include no AI usage: bring your own key or connect your own AI assistant over MCP.

## 1.1.0 - 2026-12-20

### Added
- Agent-facing server instructions (`SUDOO_MCP_INSTRUCTIONS`) that explain how to use the `odoo_*` tools and what Sudoo Cloud offers.
- Optional Sudoo Cloud tools (`sudoo_cloud_info`, `sudoo_cloud_projects`, `sudoo_cloud_branches`, `sudoo_cloud_deploy`, `sudoo_cloud_promote`, `sudoo_cloud_logs`, `sudoo_cloud_control`, `sudoo_cloud_backups`), configured with `SUDOO_CLOUD_TOKEN` and `SUDOO_CLOUD_URL`. `sudoo_cloud_info` needs no token; the others return setup instructions when it is missing.
- New `cloud` tool profile; cloud tools are also part of `v2` and `v2_dev`.
- HTTP bridge endpoints `GET /v1/tools` and `POST /v1/tool/{tool_name}` for the read-only `odoo_*` tools.

### Fixed
- README tool names now match the server: `odoo_method`, `odoo_diff`, `odoo_check_module`, `odoo_search_source`.

## 1.0.0 - 2026-12-05

Initial open-source release under the MIT license.

### Highlights
- Streamlined 12-tool MCP v2 server (`sudoo-mcp`, default `--profile v2`) for Odoo 16.0, 17.0, 18.0, 19.0, and 20.0.
- Full-stack direct-query SQLite v4 + FTS5 snapshot engine (`models`, `views`, `RNG schemas`, `OWL/JS`, `security`, `routes`, `artifacts`).
- Live custom module validator (`odoo_validate_module`) checking `__init__.py` package imports, manifests, Python AST/ORM pitfalls, official Odoo RelaxNG schemas, live XPath resolution, security ordering, and OWL/JS patterns.
- Curated versioned playbooks and inline gotchas covering Odoo 16.0 through Odoo 20.0 (including Odoo 20.0 unified `ir.access.csv` and `odoo.fields.Domain`).
- Pre-built Community-only SQLite v4 snapshots on GitHub Releases with automatic on-demand download and `sudoo snapshot pull`.
- Production `Dockerfile` and HTTP bridge (`--transport http-bridge` and `--transport streamable-http`).
