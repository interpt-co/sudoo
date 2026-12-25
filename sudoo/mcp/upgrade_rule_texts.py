"""The known changes of the playbooks and change lists in the languages of the bridge.

English comes from the lists themselves. A change that has no translation here is shown in English.
"""

from __future__ import annotations

from collections.abc import Sequence

# By the first old form in `code`: what the change is called in every language, and what to do about it.
_RULES: dict[str, tuple[str, dict[str, str]]] = {
    ".prototype, '": (
        "patch()",
        {
            "pt": "Desde o Odoo 17.0, `patch()` recebe só dois argumentos. Com o nome antigo a meio, o ecrã dá erro. Retire esse nome.",
            "es": "Desde Odoo 17.0, `patch()` recibe solo dos argumentos. Con el nombre antiguo en medio, la pantalla da error. Quite ese nombre.",
            "fr": "Depuis Odoo 17.0, `patch()` ne prend que deux arguments. Avec l'ancien nom au milieu, l'écran affiche une erreur. Retirez ce nom.",
            "de": "Seit Odoo 17.0 nimmt `patch()` nur zwei Argumente. Mit dem alten Namen in der Mitte zeigt der Bildschirm einen Fehler. Entfernen Sie den Namen.",
            "pl": "Od Odoo 17.0 `patch()` przyjmuje tylko dwa argumenty. Ze starą nazwą w środku ekran pokazuje błąd. Usuń tę nazwę.",
            "it": "Da Odoo 17.0 `patch()` accetta solo due argomenti. Con il vecchio nome in mezzo la schermata dà errore. Togli quel nome.",
        },
    ),
    "sale.subscription": (
        "sale.subscription -> sale.order",
        {
            "pt": "As subscrições passaram para `sale.order`, com `is_subscription`. Use `sale.order` e filtre por `is_subscription = True`.",
            "es": "Las suscripciones han pasado a `sale.order`, con `is_subscription`. Use `sale.order` y filtre por `is_subscription = True`.",
            "fr": "Les abonnements sont passés dans `sale.order`, avec `is_subscription`. Utilisez `sale.order` et filtrez sur `is_subscription = True`.",
            "de": "Abonnements stehen jetzt in `sale.order`, mit `is_subscription`. Verwenden Sie `sale.order` und filtern Sie nach `is_subscription = True`.",
            "pl": "Subskrypcje są teraz w `sale.order`, z polem `is_subscription`. Użyj `sale.order` i filtruj po `is_subscription = True`.",
            "it": "Gli abbonamenti sono passati a `sale.order`, con `is_subscription`. Usa `sale.order` e filtra per `is_subscription = True`.",
        },
    ),
    "LegacyComponent": (
        "LegacyComponent",
        {
            "pt": "Os componentes web antigos deixaram de existir. Reescreva este ecrã em JavaScript com OWL 2.",
            "es": "Los componentes web antiguos han desaparecido. Reescriba esta pantalla en JavaScript con OWL 2.",
            "fr": "Les anciens composants web n'existent plus. Réécrivez cet écran en JavaScript avec OWL 2.",
            "de": "Die alten Web-Komponenten gibt es nicht mehr. Schreiben Sie diesen Bildschirm in JavaScript mit OWL 2 neu.",
            "pl": "Starych komponentów webowych już nie ma. Napisz ten ekran od nowa w JavaScript z OWL 2.",
            "it": "I vecchi componenti web non esistono più. Riscrivi questa schermata in JavaScript con OWL 2.",
        },
    ),
    "numbercall": (
        "ir.cron: numbercall, doall",
        {
            "pt": "As ações agendadas já não têm os campos `numbercall` e `doall`, e o módulo não instala com eles. Retire estas linhas.",
            "es": "Las acciones programadas ya no tienen los campos `numbercall` y `doall`, y el módulo no se instala con ellos. Quite estas líneas.",
            "fr": "Les actions planifiées n'ont plus les champs `numbercall` et `doall`, et le module ne s'installe pas avec eux. Retirez ces lignes.",
            "de": "Geplante Aktionen haben die Felder `numbercall` und `doall` nicht mehr, und das Modul lässt sich damit nicht installieren. Entfernen Sie diese Zeilen.",
            "pl": "Zaplanowane akcje nie mają już pól `numbercall` i `doall`, a moduł z nimi się nie zainstaluje. Usuń te wiersze.",
            "it": "Le azioni pianificate non hanno più i campi `numbercall` e `doall`, e con essi il modulo non si installa. Togli queste righe.",
        },
    ),
    "tax_totals": (
        "tax_totals",
        {
            "pt": "O Odoo 18.0 mostra os totais de impostos de outra forma. Compare os seus relatórios de faturas e encomendas com os do Odoo 18.0.",
            "es": "Odoo 18.0 muestra los totales de impuestos de otra forma. Compare sus informes de facturas y pedidos con los de Odoo 18.0.",
            "fr": "Odoo 18.0 présente les totaux de taxes autrement. Comparez vos rapports de factures et de commandes avec ceux d'Odoo 18.0.",
            "de": "Odoo 18.0 stellt die Steuersummen anders dar. Vergleichen Sie Ihre Berichte für Rechnungen und Aufträge mit denen von Odoo 18.0.",
            "pl": "Odoo 18.0 inaczej pokazuje sumy podatków. Porównaj swoje raporty faktur i zamówień z raportami Odoo 18.0.",
            "it": "Odoo 18.0 mostra i totali delle imposte in modo diverso. Confronta i tuoi report di fatture e ordini con quelli di Odoo 18.0.",
        },
    ),
    "kanban-box": (
        "kanban-box -> card",
        {
            "pt": '`kanban-box` ainda funciona no Odoo 18.0, mas não no 19.0. Nada tem de mudar agora. Os ecrãs novos usam `<t t-name="card">`.',
            "es": '`kanban-box` todavía funciona en Odoo 18.0, pero no en 19.0. Nada tiene que cambiar ahora. Las pantallas nuevas usan `<t t-name="card">`.',
            "fr": '`kanban-box` marche encore dans Odoo 18.0, mais plus dans 19.0. Rien ne doit changer maintenant. Les nouveaux écrans utilisent `<t t-name="card">`.',
            "de": '`kanban-box` geht in Odoo 18.0 noch, in 19.0 nicht mehr. Jetzt muss sich nichts ändern. Neue Bildschirme verwenden `<t t-name="card">`.',
            "pl": '`kanban-box` działa jeszcze w Odoo 18.0, ale już nie w 19.0. Na razie nic nie trzeba zmieniać. Nowe ekrany używają `<t t-name="card">`.',
            "it": '`kanban-box` funziona ancora in Odoo 18.0, ma non in 19.0. Per ora non serve cambiare nulla. Le nuove schermate usano `<t t-name="card">`.',
        },
    ),
    "odoo.osv": (
        "odoo.osv -> odoo.fields.Domain",
        {
            "pt": "`odoo.osv.expression` está a ser substituído por `odoo.fields.Domain` e deixa de existir no Odoo 20.0. Mude para `Domain`.",
            "es": "`odoo.osv.expression` se sustituye por `odoo.fields.Domain` y deja de existir en Odoo 20.0. Cambie a `Domain`.",
            "fr": "`odoo.osv.expression` est remplacé par `odoo.fields.Domain` et n'existe plus dans Odoo 20.0. Passez à `Domain`.",
            "de": "`odoo.osv.expression` wird durch `odoo.fields.Domain` ersetzt und fehlt ab Odoo 20.0. Stellen Sie auf `Domain` um.",
            "pl": "`odoo.osv.expression` zastępuje `odoo.fields.Domain`, a w Odoo 20.0 już go nie ma. Przejdź na `Domain`.",
            "it": "`odoo.osv.expression` è sostituito da `odoo.fields.Domain` e non esiste più in Odoo 20.0. Passa a `Domain`.",
        },
    ),
    "_sql_constraints": (
        "_sql_constraints -> models.Constraint",
        {
            "pt": "O Odoo 19.0 ignora `_sql_constraints`: a regra não é criada e são aceites registos repetidos ou inválidos. Use `models.Constraint`.",
            "es": "Odoo 19.0 ignora `_sql_constraints`: la regla no se crea y se aceptan registros repetidos o no válidos. Use `models.Constraint`.",
            "fr": "Odoo 19.0 ignore `_sql_constraints` : la règle n'est pas créée et des enregistrements en double ou non valides sont acceptés. Utilisez `models.Constraint`.",
            "de": "Odoo 19.0 ignoriert `_sql_constraints`: Die Regel wird nicht angelegt, und doppelte oder ungültige Datensätze werden angenommen. Verwenden Sie `models.Constraint`.",
            "pl": "Odoo 19.0 pomija `_sql_constraints`: reguła nie powstaje, a powtórzone lub błędne rekordy są przyjmowane. Użyj `models.Constraint`.",
            "it": "Odoo 19.0 ignora `_sql_constraints`: la regola non viene creata e sono accettati record doppi o non validi. Usa `models.Constraint`.",
        },
    ),
    "move_ids_without_package": (
        "stock.picking: move_ids_without_package -> move_ids",
        {
            "pt": "O Odoo 19.0 já não tem `move_ids_without_package` em `stock.picking`, nem no código nem no ecrã. Use `move_ids`.",
            "es": "Odoo 19.0 ya no tiene `move_ids_without_package` en `stock.picking`, ni en el código ni en la pantalla. Use `move_ids`.",
            "fr": "Odoo 19.0 n'a plus `move_ids_without_package` sur `stock.picking`, ni dans le code ni à l'écran. Utilisez `move_ids`.",
            "de": "Odoo 19.0 hat `move_ids_without_package` in `stock.picking` nicht mehr, weder im Code noch auf dem Bildschirm. Verwenden Sie `move_ids`.",
            "pl": "Odoo 19.0 nie ma już `move_ids_without_package` w `stock.picking`, ani w kodzie, ani na ekranie. Użyj `move_ids`.",
            "it": "Odoo 19.0 non ha più `move_ids_without_package` in `stock.picking`, né nel codice né nella schermata. Usa `move_ids`.",
        },
    ),
    'category_id" ref="base.module_category_': (
        "res.groups: category_id -> privilege_id",
        {
            "pt": "Os grupos de utilizadores já não têm `category_id`. Crie um registo `res.groups.privilege` com essa categoria e indique-o em `privilege_id`.",
            "es": "Los grupos de usuarios ya no tienen `category_id`. Cree un registro `res.groups.privilege` con esa categoría e indíquelo en `privilege_id`.",
            "fr": "Les groupes d'utilisateurs n'ont plus `category_id`. Créez un enregistrement `res.groups.privilege` avec cette catégorie et indiquez-le dans `privilege_id`.",
            "de": "Benutzergruppen haben `category_id` nicht mehr. Legen Sie einen Datensatz `res.groups.privilege` mit dieser Kategorie an und tragen Sie ihn in `privilege_id` ein.",
            "pl": "Grupy użytkowników nie mają już `category_id`. Utwórz rekord `res.groups.privilege` z tą kategorią i wskaż go w `privilege_id`.",
            "it": "I gruppi di utenti non hanno più `category_id`. Crea un record `res.groups.privilege` con quella categoria e indicalo in `privilege_id`.",
        },
    ),
    "type='json'": (
        "@http.route: type='json' -> type='jsonrpc'",
        {
            "pt": "Este tipo de página web chama-se agora `jsonrpc`. O nome antigo ainda funciona, com avisos no registo. Escreva `type='jsonrpc'`.",
            "es": "Este tipo de página web se llama ahora `jsonrpc`. El nombre antiguo todavía funciona, con avisos en el registro. Escriba `type='jsonrpc'`.",
            "fr": "Ce type de page web s'appelle maintenant `jsonrpc`. L'ancien nom marche encore, avec des avertissements dans le journal. Écrivez `type='jsonrpc'`.",
            "de": "Diese Art von Webseite heißt jetzt `jsonrpc`. Der alte Name geht noch, mit Warnungen im Protokoll. Schreiben Sie `type='jsonrpc'`.",
            "pl": "Ten rodzaj strony nazywa się teraz `jsonrpc`. Stara nazwa jeszcze działa, z ostrzeżeniami w dzienniku. Wpisz `type='jsonrpc'`.",
            "it": "Questo tipo di pagina web ora si chiama `jsonrpc`. Il vecchio nome funziona ancora, con avvisi nel registro. Scrivi `type='jsonrpc'`.",
        },
    ),
    "ir.model.access": (
        "ir.model.access, ir.rule -> ir.access",
        {
            "pt": "O Odoo 20.0 junta os direitos de acesso e as regras de registos em `ir.access`, no ficheiro `security/ir.access.csv`. Passe os seus para esse ficheiro.",
            "es": "Odoo 20.0 une los permisos de acceso y las reglas de registro en `ir.access`, en el archivo `security/ir.access.csv`. Pase los suyos a ese archivo.",
            "fr": "Odoo 20.0 réunit les droits d'accès et les règles d'enregistrement dans `ir.access`, dans le fichier `security/ir.access.csv`. Déplacez les vôtres dans ce fichier.",
            "de": "Odoo 20.0 führt Zugriffsrechte und Datensatzregeln in `ir.access` zusammen, in der Datei `security/ir.access.csv`. Übertragen Sie Ihre in diese Datei.",
            "pl": "Odoo 20.0 łączy prawa dostępu i reguły rekordów w `ir.access`, w pliku `security/ir.access.csv`. Przenieś swoje do tego pliku.",
            "it": "Odoo 20.0 riunisce i diritti di accesso e le regole sui record in `ir.access`, nel file `security/ir.access.csv`. Sposta i tuoi in quel file.",
        },
    ),
}
# What a view takes in place of the old form, where the list says it in English words.
_NEW_FORMS: dict[str, dict[str, str]] = {
    "invisible / readonly / required inline Python expressions": {
        "pt": "uma expressão Python em `invisible`, `readonly` ou `required`",
        "es": "una expresión Python en `invisible`, `readonly` o `required`",
        "fr": "une expression Python dans `invisible`, `readonly` ou `required`",
        "de": "ein Python-Ausdruck in `invisible`, `readonly` oder `required`",
        "pl": "wyrażenie Python w `invisible`, `readonly` lub `required`",
        "it": "un'espressione Python in `invisible`, `readonly` o `required`",
    },
    "bare <group> inside <search> (strict 19.0 RelaxNG)": {
        "pt": "`<group>` sem atributos dentro de `<search>`",
        "es": "`<group>` sin atributos dentro de `<search>`",
        "fr": "`<group>` sans attributs dans `<search>`",
        "de": "`<group>` ohne Attribute in `<search>`",
        "pl": "`<group>` bez atrybutów wewnątrz `<search>`",
        "it": "`<group>` senza attributi dentro `<search>`",
    },
}


def rule_text(lang: str, code: Sequence[str], since: str, title: str, detail: str) -> tuple[str, str]:
    """The title and the text of a change. ``title`` and ``detail`` are what the list says in English."""
    name, texts = _RULES.get(code[0] if code else "", ("", {}))
    translated = texts.get(lang)
    return (f"[{since}] {name}", translated) if translated else (f"[{since}] {title}", detail)


def new_form(lang: str, words: str) -> str:
    return _NEW_FORMS.get(words, {}).get(lang, words)
