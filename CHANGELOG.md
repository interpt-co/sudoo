# Changelog

## 1.2.0 - 2026-12-26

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
- `odoo_check_module` reports a folder such as `wizards` that the main `__init__.py` forgets also when that folder has an `__init__.py` with imports of its own. It called such a module fine before, and Odoo skipped the whole folder.
- `odoo_check_module` looks at nothing outside of the module: a path with `..` in the manifest is a warning.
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
- HTTP bridge: a refused tool call says which arguments are missing and which ones the tool takes.
- A server that is reached over HTTP (`streamable-http`, `sse`) listens on this computer only unless `SUDOO_MCP_HOST` says otherwise, and starts only with a password in `SUDOO_MCP_PASSWORD`. The assistant sends it as `Authorization: Bearer <password>`. The server also answers under its real host name now.
- The first question about a version no longer makes the server look dead: tools work in the background, questions asked at the same moment each get their own answer, and the assistant hears how much of the data has arrived. `odoo_diff` gets both versions at the same time, and older data is renewed when the server starts.
- Data is only used when its checksum is right. When the list of checksums cannot be read, the download stops and the next question tries again.
- A download that fails says why and what to do: proxy, certificate, disk space, the address, the folder and the command that tries again.
- `sudoo snapshot build-v4` finds the source through `ODOO_SOURCE_PATH`, writes to the folder that the server reads, and fails when there is nothing to build.
- `sudoo snapshot info` reads the current data files, and lists all of them when no file is given.
- Reading a module and building data work on Python 3.14.
- `sudoo_cloud_promote` and the other Sudoo Cloud tools ask which branch is meant when a project has several staging or development branches, and which project when two have the same name, instead of taking the first one. Every answer names the project and the branch.
- The advice of Sudoo Cloud on the next step names only what this program has, and a build that failed is answered with `"ok": false`. When a file changed both in Sudoo and in the connected repository, `sudoo_cloud_branches` says how to bring the two together with Git.
- The commands in the setup texts get sudoo from its public repository. Commands that download or build data name the folder that the server reads.
- `sudoo_cloud_deploy` explains that a new build replaces the test database, and `mode="update_current"` keeps it. `sudoo_cloud_backups` can restore a backup.
- The steps for adding the Sudoo Cloud token work when sudoo was added before, and sudoo is then there in every folder.
- `sudoo migrate breaking-changes` and `sudoo kb show` end with an error when there is no change list for a step between the two versions, instead of showing nothing to change. The message names the tool that compares the versions.
- `sudoo kb update --file` finds the versions in the file, whatever its name is, and says what is wrong with a file that it cannot use.
- Known errors of the `sudoo` command are one line with their own exit code, and `sudoo run`, `sudoo shell` and `sudoo test` end with the exit code of Odoo.
- `sudoo rag` finds the screens of a module, and the models that it defines, when the search is limited to that module. Build the index again with `sudoo rag rebuild <version>`.
- Text in square brackets is no longer missing from the output of commands, such as `sudoo[rag]` in the install hint, the severity of a warning and `[rejected]` in an error of git.
- `--transport http-bridge` names the packages that are missing.
- `sudoo db restore` no longer loads a backup into a database that exists. It refuses the name, or replaces the database with `--replace`. A backup that is damaged, cut off or not from Odoo is an error, and then nothing is changed. `.sql.gz` files work. On a Mac the files of the backup go where Odoo looks for them.
- `sudoo db restore` and `sudoo db clean` run Odoo's own `neutralize`, so a copy also has its payment providers, deliveries, bank links and everything else switched off that an installed module knows about. A copy counts as neutralized only when that worked, and modules whose code is not on the computer are named.
- `sudoo test -m` runs the tests of a module that is installed already on Odoo 19.0 and 20.0 too, only the tests of that module, and a run without any test is an error.
- `sudoo run`, `sudoo test` and `sudoo db create` work on a new computer: they install the Python packages of Odoo, get the right Python with `uv` when it is there, and download Odoo without a GitHub account (Enterprise still needs one with access). An environment that was left without packages is completed. Odoo 16.0 and 17.0 get Python 3.11, because some of their packages can no longer be installed with 3.10. When a package cannot be built, the error names the system packages to install.
- `sudoo db create` leaves nothing behind when it fails, so the same name works in the next try. On 19.0 and later it loads demo data unless you say `--no-demo`.
- The PostgreSQL server in `sudoo.cfg` is also used by the Odoo that sudoo starts from source. Its user `postgres` is left out, because Odoo refuses to run as that one.
- User groups, record rules, actions and menus keep what the original module says when another module changes a part of them, and the answer names who changed what. With `installed_modules` only the changes of these modules count.
- `odoo_security` and `odoo_model` say for which actions a record rule counts, know access rights that are written as XML records, and mark the ones that are switched off.
- An access right that another module changes says so. In 20.0 a record without a group is shown as a limit for everyone and no longer as a permission, and a permission with a domain says that it is only for some records. Groups that are linked with `implied_by_ids` (19.0 and later) and rules in a CSV file (16.0 and 17.0) are read. `odoo_check_module` counts only a record with a group as an access right in 20.0.
- Routes of controllers that extend another controller are found, for example `/shop` and `/my/orders`. A handler that only changes another one shows the address, type and access that it keeps. The pages of mail, discuss and live chat in 20.0 (`@mail_route`) are there, and so are addresses that a loop or a function makes, such as `/events`.
- `odoo_frontend` lists all settings (props) that a component declares and says which can be left out, in every way that Odoo 16.0 to 20.0 writes them. In 20.0 that includes the ones declared one by one (`menuRef = useProps.static("menuRef", ...)`). A list that comes from another file is named (`...standardFieldProps`), and so is the parent when it can take more. It no longer mixes in the next class of the file.
- `sudoo migrate analyze` finds what a newer Odoo version refuses. It searched only `related=` strings, so it said that a module had no problems while its code and views used fields that are gone. It is now the same check as `odoo_check_module`, with the file and the line, and it also names places that can be old or right code.
- `odoo_check_module` looks up the fields that a module names inside a text: `related=`, `_order`, `_rec_name`, `currency_field`, the inverse of a One2many, domains, the expressions in views (`invisible`, `readonly`, `context`, `filter_domain`, ...), and the domains of window actions, record rules and saved filters. A default value for a field with an old name is a warning.
- `odoo_check_module` reports a version such as `18.0.1.0.0` in the manifest of a module for 19.0, because Odoo does not install that module.
- The guide to a test copy uses `odoo-bin neutralize`. The SQL that it gave before left the copy able to send real emails and to charge cards.
- The reference of the upgrade-util helpers lists only functions that exist, with their real arguments, and the examples run.
- `sudoo migrate` uses the change lists that come with sudoo. It tried to download the complete Odoo source instead, and stopped for people without access to Odoo Enterprise.
- `odoo_guide` gives only advice that is right for the version you ask for. Before, 16.0 got rules of newer versions such as `<list>` and `patch()` with two arguments, and 20.0 was told to write `ir.model.access.csv`.
- For Odoo 20.0 the guide teaches OWL 3. The code it taught before (`useState`, `static props`) does not open in 20.0.
- The change lists are checked against real Odoo: every renamed or removed model, field and module. Wrong entries are gone, for example that `sale_subscription` was merged into `sale`, and `quantity_done` leads to `quantity`.
- A module that Odoo renamed or merged leads to its new name, for example `membership` to `partnership` and `payment_ogone` to `payment_worldline`. Before, such modules were called gone.
- An upgrade over several versions is right at its end: a new name that a later version removed is no longer advised, and a field that is there again is not called removed.
- An upgrade from 16.0 to 17.0 is no longer told to use `<list>`.
- `odoo_check_module` refuses components written for OWL 2 in a module for 20.0: `useState`, `useRef`, `static props`, `t-slot`, and `state.` or `props.` without `this.` in a template. Its advice comes from the same change lists as the guide, so both say the same.
- `odoo_check_module` says what became of a module in `depends` that Odoo renamed or dropped.
- `odoo_check_module` reports code that a version removed also where a module would not even load: `@api.returns`, `odoo.registry()`, `SavepointCase`, `toggle_active()`, `registry.clear_cache()`, `useService("rpc")` and the others from the change lists. For 16.0 and 17.0 it advises the calls that these versions have.

### Added
- HTTP bridge: `POST /v1/check` runs the module check on the files in the request. Each check has a process of its own with a limit for time and memory. With `from_version` it says what the step from that version breaks. The answer names what could not be read, such as encrypted code, and the modules that there was no time for.
- The change list from Odoo 19.0 to 20.0.
- `odoo_diff` says what replaced a model or field that is gone, when the change lists know it.
- "Not found" answers from a Community snapshot say that Enterprise and custom modules are not covered, also when a filter, a route, a view type or one side of a comparison finds nothing. Every answer names the edition it is about. In `odoo_check_module` everything that such a module could bring along is a warning that says so, never a critical finding.

### Changed
- The benchmark table in the README counts ten tasks. Two are left out until they have been run again, because one asked for a file that Odoo 20.0 does not have and the other accepted a screen that did not open.
- HTTP bridge: `odoo_check_module` is no longer served by `POST /v1/tool`, because the files of a caller are not on the machine of the bridge. Send them to `POST /v1/check` instead. Over MCP the tool takes a folder as before.
- New snapshot data (revision 2, release `snapshots-v4-r2`). An older file with Community data is replaced automatically on first use. Older files keep working, and data built with Enterprise is never replaced: build it again with `sudoo snapshot build-v4`.
- `sudoo snapshot pull` says when it could only get older data. `--require-current` makes it fail then, and the Docker image is built that way.
- The README starts with the address that needs no installation, says how to install `uv`, and what to do when an app cannot find `uvx`.
- Installing sudoo no longer brings `anthropic`, `paramiko`, `jinja2` and `libcst`, which nothing uses any more. The `mcp` extra is gone: MCP was always part of a normal installation.
- The Sudoo Cloud plans and the Odoo.sh comparison are read from one file, `sudoo/mcp/plan_catalog.json`. The comparison is now worked out from the public Odoo.sh list prices for the same workers, storage and staging branches: 139, 282 and 580 EUR a month.
- Every Sudoo Cloud price says that VAT is excluded.
- The texts about Sudoo Cloud no longer offer AI with keys of your own. Your own assistant does the work there.

### Removed
- HTTP bridge: `POST /v1/analyze`. It named files and problems in a module that it had not read. `POST /v1/check` with `from_version` reads the files.
- The first generation of MCP tools, which needed data files in a format that is no longer published. `--include-rag` has no effect any more: the profile `all` has the rag tools when `sudoo[rag]` is installed.
- `sudoo snapshot build` and `build-all`, which wrote the old format, and the `--cache` option of `sudoo rag index`, which read it.
- `sudoo kb update --source` and `--git`, and the step of `sudoo migrate` that wrote a change list from the Odoo source. It needed copies of both Odoo versions and guessed which names belong together. Compare two versions with `odoo_diff`, and add a list of your own with `sudoo kb update --file`. Lists that sudoo wrote before are no longer read. Add your own list again, because it has a new place.
- The Docker workspace with its own AI agent: `sudoo workspace`, its `--summon` option for upgrades and the `sudoo-agent` command. It could not be built outside our own company, and it needed an Anthropic API key. Your own assistant does the work. If you ever tried `--summon`, delete the folder `.sudoo-workspace` in your project: it holds a copy of your Claude login and of the settings of your MCP servers, also when the start failed.
- The tools that worked only inside that workspace (`install_module`, `update_module`, `restart_odoo`, `run_odoo_tests`, `validate_module`, `db_*`, `prompt_user`, `signal_*`). Your assistant can use `sudoo test`, `sudoo run` and `sudoo db` instead, and `odoo_check_module` checks a module. The profiles `v2_dev`, `workspace`, `dev`, `intelligence` and `upgrade` are gone with them, and a client that still asks for one gets `v2`.
- `sudoo sh dump` and `sudoo sh rebuild`, which did not work with a normal Odoo.sh account. Download a backup on the Backups tab of the branch, and restore it with `sudoo db restore`.
- `sudoo migrate generate` and `sudoo migrate scripts`. They wrote scripts for the fields of Odoo itself, which Odoo's own upgrade already changes, and SQL that stopped the upgrade. The code of the module stayed as it was, but its version said that it was ready. Your assistant changes the code, with `sudoo migrate analyze` or `odoo_check_module` to check it. The guides say when a module needs a script and how to write it.
- `sudoo scaffold`. It reported success for modules that Odoo could not install, for files that Odoo never loaded and for screens of another version, and it wrote over files that were there. Your assistant writes these files, and `odoo_check_module` finds what is missing.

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
