# Config bridge

Keep Home Assistant settings in YAML when Home Assistant itself keeps them
somewhere else.

Home Assistant keeps some settings only in config entries, private
`.storage` files and registries, where they are set from the UI and are not
reviewable, reproducible or in git: MQTT's broker connection, InfluxDB's
connection, Donetick's connection and lists, the HTTP server's settings, the
network adapters discovery
listens on, areas, the energy dashboard's meters, and
what a person can change about a device or an entity (its name, area, labels,
whether it is disabled, and for an entity its id, icon, aliases and whether
it is hidden).
This component reads a `config_bridge:` block and makes Home Assistant match
it on every boot. Anything changed in the UI is put back at the next
restart. Other integrations can pin their own entities the same way, from
their own config (see [Claims](#claims-from-other-integrations)).

```yaml
config_bridge:
  http:
    use_x_forwarded_for: true
    trusted_proxies:
      - 10.244.0.0/16
      - 10.96.0.0/12
  mqtt:
    broker: mosquitto.automation.svc.cluster.local
    username: !secret mqtt_username
    password: !secret mqtt_password
  influxdb:
    url: http://influxdb2.observability.svc.cluster.local:8086
    database: homeassistant
    username: homeassistant
    password: !secret influxdb_password
  donetick:
    url: http://donetick.productivity.svc.cluster.local:2021
    token: !secret donetick_token
  network:
    adapters:
      - eth0
      - 192.168.20.0/24
  areas:
    mode: exclusive
    items:
      kitchen:
        name: Kitchen
        icon: mdi:stove
        floor_id: ground
      lounge:
        name: Living Room
        aliases:
          - family room
  devices:
    items:
      mqtt:
        zigbee2mqtt_0x001788010c6f92e4:
          area_id: dining
  entities:
    items:
      light.kitchen_lights_all:
        area_id: kitchen
  energy:
    energy_sources:
      - type: grid
        stat_energy_from: sensor.grid_import_energy
        stat_energy_to: sensor.grid_export_energy
      - type: solar
        stat_energy_from: sensor.solar_energy
```

It is ordinary YAML, so `!secret`, `!include` and packages all work. The
block can be split across package files; Home Assistant merges it, and a
setting defined twice is an error.

## How it behaves

Each thing it manages is an **object type**. Each object type is reconciled
at boot, inside its own error boundary, and ends up in one of three states:

- **In sync:** nothing to do.
- **Applied:** the writes were made, and re-reading Home Assistant confirmed
  them. They're logged at info level.
- **Reported:** nothing was written. A repair issue (Settings → Repairs) gives
  the reason and the exact changes it would have made, with secrets redacted.

An object type can be in sync or applied except for some items it has nothing
to write to, which don't hold up the rest. If a person should look at them, a
repair issue lists them. If they are only expected later, they are logged at
info level. So far only [`devices`](#devices) does this, for devices that
aren't registered.

Object types run in a fixed order, whatever order the YAML lists them in.
Those that wait for Home Assistant to start run one after another, so one can
rely on what an earlier one wrote: `devices` and `entities` on the areas
`areas` made, and `energy` on the entity ids `entities` pinned.

An object type reports instead of applying in three cases:

- `report_only: true` is set on it.
- It refuses the plan itself, for example an HTTP config Home Assistant
  couldn't bind.
- Anything goes wrong: an unfamiliar storage version, a live object with
  settings the bridge doesn't know, a reference to something that doesn't
  exist, a module that fails to import, or an unexpected exception.

The object types read and write Home Assistant internals, and each one
checks that the internals it uses are the ones it was written against. When
they aren't, that object type reports and says what differs, the others
carry on, and Home Assistant's setup never fails because of it. Nothing
sticks: every boot tries again.

Typos are different. Every object type's YAML is checked by
`CONFIG_SCHEMA`, so `check_config` rejects a bad block in CI before it
ships. Home Assistant's *own* rules for an object type (the HTTP store's
schema, for example) are applied inside that object type's boundary
instead, so that a mismatch there stops only that object type.

## Object types

### `http`

The settings of Home Assistant's `http:` key (`base_url` excepted), in the
same shape. Anything left out is Home Assistant's default. The whole config
comes from the YAML.

The HTTP server binds before any custom component loads, so a change never
applies on the boot where the bridge runs. Home Assistant's own mechanism for
this is a store with a `stable` slot and a `pending` trial for the next boot.
If nothing promotes the trial within five minutes, Home Assistant reverts it
and restarts. The bridge works with that mechanism:

- **The YAML differs from `stable`:** it stages the YAML as `pending`. This
  takes effect at the next restart. **The bridge never restarts Home
  Assistant.**
- **Home Assistant is running on that trial:** it promotes the trial straight
  away, before the timer fires.
- **Home Assistant is running on a trial made in the UI:** it discards that
  trial, or replaces it with the YAML's config and cancels the revert. Either
  way no restart happens, and the UI change is gone at the next boot.
- **Home Assistant couldn't bind the YAML's config:** it reports, and never
  stages that config again until the YAML changes.
- **A trial was reverted before it could be promoted:** it re-stages it once,
  then reports.

After a rebuild with an empty `.storage`, the first boot runs on Home
Assistant's defaults, so ingress is broken until the second boot. Restart the
pod once (`kubectl rollout restart`) to get it back.

Leave `report_only` alone while a staged config is waiting. Report-only
doesn't promote, so Home Assistant's own timer reverts the trial and restarts
once.

### `mqtt`

The broker connection entry. MQTT allows only one entry, so an existing entry
made in the UI is adopted and updated in place. It keeps the same entry id,
so its devices and history stay attached. An entry is created only if none
exists. MQTT reconnects on the same boot.

| setting | default |
|---|---|
| `broker` | required |
| `port` | `1883` |
| `protocol` | `"5"` (or `"3.1.1"`, `"3.1"`) |
| `transport` | `tcp` (or `websockets`, with `ws_path`, `ws_headers`) |
| `username`, `password`, `client_id`, `keepalive` | unset |
| `certificate` (`auto` or a PEM), `client_cert` + `client_key`, `tls_insecure` | unset |
| `discovery` | `true` |
| `discovery_prefix` | `homeassistant` |
| `discovery_qos` | `0` |
| `birth_message`, `will_message` | Home Assistant's `homeassistant/status` messages; `false` disables them |

The bridge writes the same shape MQTT's own dialogs would store. It refuses to
write in two cases:

- **MQTT's config entry version isn't 2.1:** the version this was written
  against.
- **The live entry has settings the bridge doesn't know:** replacing the entry
  would delete them.

### `influxdb`

The InfluxDB connection entry. Home Assistant is removing InfluxDB's YAML
connection keys (`host`, `token`, `bucket` and the rest), so the connection now
lives in a config entry. InfluxDB allows only one entry, so an existing one,
whether made in the UI or imported from the old YAML, is adopted and updated
in place. An entry is created only if none exists.

Its keys pick the API. For the 2.x API (InfluxDB 2.x, or InfluxDB 3):

| setting | default |
|---|---|
| `url` | required, e.g. `http://influxdb:8086` |
| `token` | required; an API token with write access to the bucket |
| `organization` | required; the organization's ID, quoted so YAML keeps it a string (InfluxDB 3 ignores it, but it has to be set) |
| `bucket` | required; for InfluxDB 3, the database |

For the 1.x API (InfluxDB 1.x, or InfluxDB 2.x through a v1 user, whose
password can be chosen where a 2.x token can't):

| setting | default |
|---|---|
| `url` | required; split into host, port, `ssl` and path as InfluxDB's own dialog does |
| `database` | required; for InfluxDB 2.x, the bucket's name |
| `username`, `password` | unset; together or not at all |

And for either:

| setting | default |
|---|---|
| `verify_ssl` | `true` |
| `ssl_ca_cert` | unset; a path to a CA certificate file |

```yaml
influxdb:
  url: http://influxdb2.observability.svc.cluster.local:8086
  database: homeassistant
  username: homeassistant
  password: !secret influxdb_password
```

An entry on the other API is replaced when the YAML switches.

What gets written to InfluxDB (`include`, `exclude`, `tags`,
`measurement_attr` and the other options) stays under Home Assistant's own
`influxdb:` key, which InfluxDB reads at setup. The bridge doesn't touch it.
Leave the connection keys out of that block. If they're there, Home
Assistant imports them and raises its own deprecation repair.

Home Assistant tries to import an `influxdb:` block whenever no entry exists.
With no connection keys in the block, that import aims at `localhost` and
fails. So on the boot that first adds both the bridge's entry and the
`influxdb:` block, Home Assistant may raise an "import failed" repair. It
clears at the next restart: by then the entry exists and Home Assistant
doesn't import again.

InfluxDB doesn't reload itself when its entry changes, so the bridge reloads
it, and a change applies on the same boot. The bridge refuses to write in
two cases:

- **InfluxDB's config entry version isn't 1.1:** the version this was written
  against. Checking it imports InfluxDB's config flow, so the bridge installs
  InfluxDB's requirements first, as loading InfluxDB would.
- **The live entry has settings the bridge doesn't know:** replacing the entry
  would delete them.

### `donetick`

The [Donetick](https://github.com/donetick/donetick-hass-integration) entry: the
server connection, which todo lists it makes, and who gets credit for a
completion. Donetick is a custom integration, and it keeps all of this in its
entry's `data`, its options dialogs included.

| setting | default |
|---|---|
| `url` | required, e.g. `http://donetick:2021` |
| `token` | required; a Donetick API token |
| `show_due_in` | `7`; days ahead a task shows up, `0` for no limit |
| `show_no_due_date` | `true`; show tasks with no due date |
| `create_unified_list` | `true`; one list of every task |
| `create_project_lists` | `false`; a list per project |
| `create_assignee_lists` | `false`; a list per circle member |
| `refresh_interval` | `900`; seconds between polls |
| `map_completion_user` | `false`; credit a completion to the Donetick user mapped to the HA user who made it |
| `user_mapping` | none; HA username to Donetick user id |
| `unmapped_user` | `existing` (credit the assignee) or `require_mapping` (refuse the completion); only with `map_completion_user: true` |

The defaults are Donetick's own, and the bridge writes the same shape
Donetick's own dialogs store.

```yaml
donetick:
  url: http://donetick.productivity.svc.cluster.local:2021
  token: !secret donetick_token
  map_completion_user: true
  user_mapping:
    nick: 1
    britta: 3
```

`user_mapping` is keyed by the username a person logs in with, not by HA user
id as Donetick stores it: user ids are random, so they would differ on every
install. The bridge looks each username up at boot and reports one that isn't
exactly one active person. A mapping without `map_completion_user` still
counts: Donetick uses it for `completed_by_ha_user` and its card editor.
`map_completion_user` without a mapping is refused, since every completion
would fall through to `unmapped_user`.

Donetick allows more than one entry, but gives none a unique id. The bridge
manages exactly one: an existing entry made in the UI is adopted and updated
in place, and an entry is created only if none exists. Updating in place
matters here, because Donetick's entity unique ids include the entry id: a
new entry would re-create every todo list and sensor under new entity ids. A
loaded entry reloads itself when it changes, so a change applies on the same
boot. The bridge refuses to write in four cases:

- **There's more than one Donetick entry:** nothing says which to adopt.
- **Donetick's config entry version isn't 1.1:** the version this was written
  against, read from Donetick's config flow.
- **The live entry has settings the bridge doesn't know:** replacing the entry
  would delete them.
- **A username in `user_mapping` doesn't resolve:** no user logs in with it,
  that user is deactivated, or two usernames are the same user.

### `network`

Which adapters Home Assistant's discovery (mDNS and SSDP) listens on: Settings
→ System → Network. `adapters` lists interface names, networks, or both. A
network picks every adapter with an address in it. That matters here because
multus names its interfaces `net1`, `net2`, … in the order the pod's
annotation lists them, while the subnet is what actually identifies the VLAN.
Every entry has to match an adapter. Home Assistant quietly falls back to
auto-detection on an unknown name, so the bridge reports instead.
`adapters: []` means auto-detect.

Discovery binds before the bridge runs, so a change takes effect at the next
restart.

### `areas`

The area registry. Each key under `items` is the area id: the thing
automations, templates and dashboards refer to. That makes a rename an
update, not a recreate that would drop every device's assignment.

```yaml
areas:
  mode: exclusive                   # or owned; required
  items:
    kitchen:
      name: Kitchen                 # required
      icon: mdi:stove
      floor_id: ground              # must exist
      labels:                       # label ids; must exist
        - downstairs
      aliases:
        - cooking
      picture: /local/kitchen.jpg
      temperature_entity_id: sensor.kitchen_temperature
      humidity_entity_id: sensor.kitchen_humidity
```

- **`exclusive`:** the YAML is every area. Areas it doesn't list are deleted.
- **`owned`:** the YAML is the bridge's share. Areas it lists are managed, and
  existing ones are adopted. An area is deleted only if the bridge managed it
  and it has since left the YAML. Areas made in the UI and never listed are
  left alone. The owned set is kept in `.storage/config_bridge`. If that file
  is lost, previously owned areas are left in place rather than deleted.

Fields the YAML leaves out are cleared. Areas are reconciled once Home
Assistant has started, because the temperature and humidity sensors have to
exist first. Anything that would make a write fail is checked before anything
is written:

- a missing floor or label
- a sensor that isn't one
- a name another area already has

`mode: exclusive` with no items is refused.

### `devices`

Device registry entries, pinned. Devices are keyed by an identifier their
integration gives them, under that integration's domain: what stays the same
across rebuilds. For zigbee2mqtt devices that is `zigbee2mqtt_<ieee address>`
under `mqtt`.

```yaml
devices:
  items:
    mqtt:
      zigbee2mqtt_0x001788010c6f92e4:
        area_id: dining             # must exist
        name: Dining centre 1       # the name it is shown by
        labels:                     # label ids; must exist
          - lights
        disabled: false
      zigbee2mqtt_0x282c02bfffe7b967:   # nothing listed: every field its default
```

Every field above is pinned, listed or not. A field left out goes back to its
default: no area, the integration's own name, no labels, not disabled. A
device's entities with no area of their own are in its area, so this is
where a zigbee device's room goes.

- **`disabled`** means disabled by a user. A device its integration or
  config entry disabled is left that way unless the item says otherwise.
- **Not managed:** everything the integration sets (its own name,
  manufacturer, model, firmware, connections).

The bridge manages only the devices that are listed, by the YAML or by a
claim, and releases one that stops being listed, as `entities` does. The
listed identifiers are kept in `.storage/config_bridge`. If that file is
lost, a device no longer listed keeps its pinned values rather than being
released.

A device the YAML lists doesn't have to be registered, and the others are
pinned either way:

- **The bridge has never pinned it:** it is waited for, with a line in the log
  and no repair issue. A device can be listed before it is paired. A mistyped
  identifier looks the same.
- **The bridge pinned it before:** it has gone, and a repair issue says so
  until it is back or no longer listed.

Either kind is pinned as soon as it is registered, without a restart. That is
a full run of `devices`, so it also puts back anything changed in the UI on
the other listed devices since the boot.

Devices are reconciled once Home Assistant has started, after `areas`.
Anything that would make a write fail is checked before anything is written:

- a claimed device that isn't in the device registry: the claim comes from the
  device's own integration, so it should be there
- an identifier more than one device has (identifiers are only unique
  within a config entry)
- an area or label that doesn't exist
- a device listed twice, by the YAML and a claim or by two claims

`devices` runs even when the YAML doesn't list it, for the claims.

### `entities`

Entity registry entries, pinned. Each key under `items` is an entity id.

```yaml
entities:
  items:
    light.kitchen_lights_all:
      area_id: kitchen              # must exist
      name: Kitchen lights
      icon: mdi:ceiling-light
      aliases:
        - kitchen
      labels:                       # label ids; must exist
        - downstairs
      hidden: false
      disabled: false
    sensor.fridge_door_battery:     # nothing listed: every field its default
    media_player.gym:               # found by unique id, then given this id
      unique_id: [music_assistant, pl461c59342efe]
```

Every field above is pinned, listed or not. A field left out goes back to the
integration's own value: no name or icon of its own, no area of its own (so
its device's area applies), no aliases but the entity's name, no labels, not
hidden or disabled. The entity id is pinned too, so an entity renamed in the
UI is renamed back.

- **`hidden` and `disabled`** mean hidden or disabled by a user. An entity
  its integration hid or disabled is left that way unless the item says
  otherwise. Enabling or disabling a YAML-configured entity takes effect at
  the next restart.
- **Not managed:** the entity's options (display precision, unit, voice
  assistant exposure), its categories, and a device class override, which is
  always cleared.

**`unique_id`** says which entity an item means: the integration's domain and
the integration's own id for the entity. Without it, the item means whichever
entity has the listed id, so the entity must already be called that. With it,
the bridge finds the entity whatever it is called and renames it, so an entity
that Home Assistant gave a poor id gets a good one, and gets it again if the
registry is rebuilt. Home Assistant shows neither part in the UI; both are in
`.storage/core.entity_registry`, as `platform` and `unique_id`. Changing the
key of an item that has a `unique_id` renames the entity. Nothing that refers
to the old id, such as an automation or a dashboard, is changed.

The bridge manages only the entities that are listed, by the YAML or by a
claim. One that stops being listed is released: its fields go back to the
integration's own values once, and it is left alone from then on. Entities
never listed are untouched.

The listed entities and their registry ids are kept in
`.storage/config_bridge`. The registry id is what finds an entity renamed in
the UI. If the file is lost, an entity renamed since is reported missing
rather than renamed back (unless its item has a `unique_id`), and one no
longer listed keeps its pinned values rather than being released.

Entities are reconciled once Home Assistant has started, after `areas`, so
every integration's entities are registered and an area created on the same
boot already exists. Anything that would make a write fail is checked before
anything is written:

- an entity that isn't in the entity registry
- an entity id that another entity already has
- an entity listed under two ids
- an area or label that doesn't exist
- an entity listed twice, by the YAML and a claim or by two claims

An entity is in the registry from the first boot its integration sees it. One
discovered for the first time on this boot, over MQTT say, is reported once
and applied at the next boot.

`entities` runs even when the YAML doesn't list it, for the claims.

### `energy`

The energy dashboard's preferences: Settings → Dashboards → Energy. The YAML
is the whole set, in the shape Home Assistant stores it, so the keys are the
ones `config_bridge.export` returns.

```yaml
energy:
  energy_sources:                   # in the order the dashboard shows them
    - type: grid
      stat_energy_from: sensor.grid_import_energy
      stat_energy_to: sensor.grid_export_energy
      stat_rate: sensor.grid_power  # positive importing, negative exporting
      number_energy_price: 0.12     # or entity_energy_price, or stat_cost
      number_energy_price_export: 0.04
    - type: solar
      stat_energy_from: sensor.solar_energy
      stat_rate: sensor.solar_power
  device_consumption:
    - stat_consumption: sensor.fridge_energy
      name: Fridge
  device_consumption_water: []
  device_consumption_gas: []
```

| source `type` | keys |
|---|---|
| `grid` | `stat_energy_from`, `stat_energy_to`, `stat_cost`, `entity_energy_price` or `number_energy_price`, `stat_compensation`, `entity_energy_price_export` or `number_energy_price_export`, `stat_rate` or `power_config`, `name`; at least one meter or power sensor |
| `solar` | `stat_energy_from` (required), `stat_rate`, `config_entry_solar_forecast`, `name` |
| `battery` | `stat_energy_from` and `stat_energy_to` (required), `stat_rate` or `power_config`, `stat_soc`, `capacity`, `name` |
| `gas`, `water` | `stat_energy_from` (required), `stat_rate`, `stat_cost`, `entity_energy_price` or `number_energy_price`, `name` |

A device takes `stat_consumption` (required), `stat_rate`, `name` and
`included_in_stat`. A `stat_*` key is an entity id or an external statistic
(`source:id`). `power_config` is one of `stat_rate`, `stat_rate_inverted`, or
`stat_rate_from` with `stat_rate_to`; Home Assistant makes a sensor for the
last two and points the source's `stat_rate` at it.

A list left out is empty, so a dashboard set up in the UI and not in the YAML
is cleared. A source is stored with every key its type always has, set to
null when the YAML leaves it out, exactly as the energy dialogs save it, so a
dashboard set up in the UI and the same one in the YAML are in sync.
`config_entry_solar_forecast` lists config entry ids, which change when the
forecast integration is set up again.

The preferences are written through the same call the energy page's save
makes, once Home Assistant has started and after `entities`. The cost sensors
energy makes for a price appear on the same boot. Before anything is written,
the rendered preferences have to pass Home Assistant's own energy schemas,
which know rules the YAML's schema doesn't, such as a meter used by two grid
connections. It also reports:

- when the energy integration isn't loaded (it is part of `default_config:`)
- when a live source or device has a key the bridge doesn't know, since
  replacing the lists would delete it

Whether each statistic exists isn't checked. The energy dashboard reports a
missing or misconfigured one itself.

## Claims from other integrations

An integration whose entities have unique ids, or that has devices, has
registry entries a person can edit in the UI. To keep those in git too, it
claims them at setup, in the shape of `entities`' and `devices`' items:

```python
from custom_components.config_bridge import claim_devices, claim_entities

claim_entities(hass, DOMAIN, {
    "switch.kitchen_killswitch": {"area_id": "kitchen"},
})
claim_devices(hass, DOMAIN, {
    DOMAIN: {"fixture_kitchen": {"area_id": "kitchen"}},
})
```

The bridge then pins them exactly as if the YAML listed them, and its reports
name the integration that claimed each one. The data stays in that
integration's own config; the bridge only enforces it.

- **Claiming again** replaces the integration's previous claim of that kind.
  One it no longer claims is released at the next boot.
- **Timing:** claims are read once Home Assistant has started, so claim during
  setup. A claim made later applies at the next boot.
- **Devices** exist only for an integration set up from a config entry.
  Home Assistant ignores `device_info` on entities of an integration set up
  from YAML, so such an integration has only entities to claim.
- **A bad item** raises `ValueError` straight away, since it's a bug in the
  claiming integration.
- **Without the bridge:** the claim functions import no Home Assistant and
  need nothing set up, so it can be called either way. It only records the claim.
  To know whether it will be applied, list `config_bridge` in the manifest's
  `after_dependencies` and check `"config_bridge" in hass.config.components`.

## Getting started

1. Add an empty `config_bridge:` block and restart. That loads the component
   with nothing to manage.
2. Call `config_bridge.export` from Developer Tools → Actions. It returns what
   Home Assistant has for every object type, in this YAML's shape, with
   secrets redacted. For `network`, it also lists the available adapters and
   their subnets.
3. Paste that into the YAML, with `report_only: true` on each object type, and
   deploy.
4. Check Settings → Repairs. An object type with no issue is in sync. An issue
   lists exactly what would change.
5. Remove `report_only` from each object type once its diff is what you meant.

## Layout

```
custom_components/config_bridge/
├── __init__.py          CONFIG_SCHEMA and setup: wires the two halves together
├── claims.py            claim_devices and claim_entities, for other integrations
├── lib/                 the engine every object type shares
│   ├── object_type.py   ObjectType: how an object type is registered
│   ├── kind.py          Kind: the interface an object type's HA side implements
│   ├── schema.py        the config_bridge: block, from the object types' schemas
│   ├── validators.py    validators the schemas share
│   ├── diff.py          field-by-field diffs, with secrets redacted
│   ├── plan.py          plans, and how reports render them
│   ├── collection.py    exclusive and owned planning for keyed collections
│   ├── claims.py        other integrations' items, merged with the YAML's
│   ├── runner.py        error boundaries, repair issues, the export action
│   └── ledger.py        the state object types keep between boots
└── object_types/
    ├── __init__.py      OBJECT_TYPES: the registry
    └── <name>/
        ├── __init__.py  OBJECT_TYPE: the name, the schema and the Kind
        ├── model.py     the YAML's schema and every decision; no HA imports
        └── kind.py      the Kind: reads HA for the model, writes its plan back
```

Only `lib/runner.py`, `lib/ledger.py` and each object type's `kind.py` import
Home Assistant, so everything else is unit tested with pytest and probatio
alone. `tests/test_no_ha_imports.py` enforces that. The tests follow the same
split: `tests/lib/` and `tests/object_types/` for the unit tests,
`tests_integration/test_runner.py` and `tests_integration/object_types/` for
the integration tests.

The runner imports each Kind inside that object type's error boundary, so a
Kind whose Home Assistant imports fail stops only its own object type.

## Adding an object type

1. **The model:** `object_types/<name>/model.py`, with the YAML's `SCHEMA`
   (without `report_only`; the engine adds that) and the rendering and
   decisions. No Home Assistant imports; this is what the unit tests cover.
2. **The Kind:** `object_types/<name>/kind.py`, a `Kind` subclass that plans,
   applies, verifies and exports. It reads Home Assistant into plain data for
   the model, and writes the model's plan back.
3. **A guard:** the Kind checks that the internal it depends on (a storage
   version, an entry version) is the one it was written against, and raises
   `KindError` if not. That turns a mismatch into a report instead of a bad
   write.
4. **The registration:** `object_types/<name>/__init__.py` defines
   `OBJECT_TYPE`, and `object_types/__init__.py` adds it to `OBJECT_TYPES`. Its place in
   `OBJECT_TYPES` is the order it runs in. Set `runs_unlisted=True` on an
   object type that has work to do without YAML, as `entities` does for
   claims.

## What it depends on

| object type | Home Assistant internal |
|---|---|
| `http` | `components.http.config`: the store, storage version 3.2; `util.ssl.SSLProfile`, the profiles `ssl_profile` takes |
| `mqtt` | `hass.config_entries`; MQTT entry version 2.1 |
| `influxdb` | `hass.config_entries`; InfluxDB entry version 1.1, read from its config flow |
| `donetick` | `hass.config_entries`; Donetick entry version 1.1, read from its config flow; `hass.auth` users and their `homeassistant` credentials |
| `network` | `components.network.network.async_get_network`; storage version 1 |
| `areas` | the area, floor and label registries (public helpers) |
| `devices` | the device, area and label registries (public helpers); `async_get_devices`, since identifiers are unique only per config entry |
| `entities` | the entity, area and label registries (public helpers); entity aliases as a list holding `COMPUTED_NAME` |
| `energy` | `components.energy.data`: the energy manager and its schemas, storage version 1.5; `energy.helpers.generate_power_sensor_entity_id` |

When an object type reports because one of these differs, its repair issue
names what differs. The integration tests run against the Home Assistant
release homelab deploys and the Donetick commit hass-configs pins, both
pinned in `.github/workflows/ci.yml`.

## Development

Schemas are written with probatio, the validation library Home Assistant
uses (it answers to `import voluptuous` inside Home Assistant as well), by its
own name: `import probatio`, never an alias such as `vol`, as in Home
Assistant's code. ruff enforces that (ICN001). The unit tests need only
pytest and probatio. The integration tests need Python
3.14.2 or later, because they run against the Home Assistant release homelab
deploys, and a checkout of the Donetick integration at the commit CI pins.

```sh
pip install pytest probatio==0.13.0 pytest-homeassistant==2026.12.2 habluetooth==7.2.1 tzdata influxdb==5.3.2 influxdb-client==1.50.0 ruff==0.16.8
git clone https://github.com/donetick/donetick-hass-integration
git -C donetick-hass-integration checkout 60c0a9d697aee4e31aa54ce1351d793327bd5925
python -m pytest tests/ -c tests/pytest.ini
python -m pytest tests_integration/ -c tests_integration/pytest.ini
ruff check custom_components/ tests/ tests_integration/
ruff format --check custom_components/ tests/ tests_integration/
```
