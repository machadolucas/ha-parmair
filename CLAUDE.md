# Parmair MAC integration — agent guide (CLAUDE.md, symlinked as AGENTS.md)

## What this is

Home Assistant custom integration (domain `parmair`) for Parmair MAC
ventilation/heat-recovery units over Modbus TCP, plus a bundled Lovelace card
(`frontend/parmair-card.js`). Developed against a Parmair REXO 120 MAC
(Multi24 controller, register map spec "Modbus Parmair" V1.87). Distributed
via HACS from `machadolucas/ha-parmair`.

## Modbus contract (read before touching modbus.py / registers.py)

- **On-wire address = spec register number + 1000.** `RegisterDef.register`
  stores the spec number (1–245); `RegisterMap.address()` adds the offset.
  Example: IV01_CONTROLSTATE_FO is register 185 → address 1185.
- **Unit id 0** (`modbus.UNIT_ID_DEFAULT`, passed at borrow time). The unit
  also answers on id 1, but 0 is the documented one. tmodbus verifies the
  echoed unit id and raises `ModbusDesyncError` on a mismatch (dropping the
  link) instead of silently skipping the frame the way pymodbus did — which is
  what used to turn the cross-talk below into an unexplained timeout.
- Values are int16; spec Min/MaxLimit are engineering units (already scaled).
  `Kerroin` 10 → scale 0.1, 100 → scale 0.01. Absent optional sensors read
  **-1** (`absent_sentinel`; `decode()` maps it to `None`).
- **We do not own the connection.** The unit is borrowed from the core
  `modbus` integration via `async_get_unit` (entry-bound) or
  `async_get_temporary_unit` (config flow), which shares and refcounts one
  connection per endpoint. Two invariants follow, and breaking either is a
  bug: **never** close or disconnect the shared connection (`client.close()`
  only gives up our hold; `unit.disconnect()` is allowed *only* as a
  retry-time measure), and **never** reload the entry from
  `on_connection_lost` — recovery is the next transaction's warm-up.
- The Multi24 is slow and cannot pipeline: spacing is delegated to
  `unit.set_message_spacing(INTER_TRANSACTION_DELAY)`. That spacing is **per
  unit id**, not bus-wide (tmodbus: `pacer.set_unit_spacing(unit_id, …)`):
  the pacing lock is taken only for requests whose unit id (or connection) has
  a spacing set, and the TCP transport pipelines by transaction id. So another
  consumer borrowing unit id 1 on the same connection is neither spaced nor
  serialized against our unit id 0. Our own `asyncio.Lock` remains, and is
  only about keeping *our* multi-step sequences (warm-up + request + retry)
  atomic against a concurrent verify-read.
- Reads/writes retry 3× (`RETRY_BACKOFF`). The warm-up read of
  `WARM_UP_ADDRESS` is **lazy**, gated on `unit.connected` — that also catches
  drops we did not cause (a desync the backend handled, another holder's
  teardown), which a "we saw a drop" flag would miss. A failed attempt
  discards the link (the last one included, so a caller that gives up doesn't
  hand the next one a link we know is broken); an error *response* does not,
  since the controller demonstrably answered — see
  `ParmairConnectionError.device_answered`. Exception codes 1–3 (illegal
  function/address/value) are `deterministic` and not retried at all. A
  released client (`close()` ran) fails fast with `ParmairClientReleasedError`
  — no retries and never a disconnect of a link it no longer holds.
- When a transaction's last attempt failed at the warm-up (the link could not
  be established), the error carries `link_unreachable=True`; the coordinator
  then marks the rest of the cycle's blocks failed without I/O (previous
  values kept, `block_failures` counted). Any other block failure keeps the
  per-block tolerance.
- Each request is bounded by `REQUEST_TIMEOUT` because core fixes the shared
  connection's own timeout at 10 s, longer than a whole poll cycle, and
  consumers cannot override it.
- ⚠ **Two simultaneous Modbus TCP clients corrupt each other** on this
  controller (responses leak across sockets, observed live). Sharing one
  connection is now the *fix* for consumers that borrow through `modbus`
  (which is why the options-flow redetect borrows instead of dialling its
  own), but it says nothing about a poller outside HA, or a core `modbus:`
  YAML hub — never test against the real unit while one of those is attached.
- Gap-spanning block reads work (verified live up to 65 registers spanning
  undefined registers). If a future unit faults on them, set
  `registers.MAX_GAP = 0`.

## Architecture

| Module | Purity | Role |
|---|---|---|
| `registers.py` | pure | v1.87 register map, `build_read_plan()` block coalescing, `encode`/`decode` |
| `capabilities.py` | pure | parse config registers 240–245 + probe sentinels → `Capabilities`; gates entities & read plan |
| `summer_auto.py` | pure | dwell state machine for the summer-mode automation |
| `write_hold.py` | pure | which reads to believe in the seconds after a write |
| `flat_signal.py` | pure | whether a week of hourly CO₂ means still moves (with the measurements behind the threshold) |
| `co2_check.py` | HA | daily: reads the CO₂ sensor's own statistics, raises/clears `co2_flat`. The recorder is optional |
| `cooking_detect.py` | pure | online per-sensor baselines (EMA + EW abs-residual, one-sided z, slope-z) fused into a hysteretic cooking detection; confirmation also needs the fused *onset* score (rise within `ONSET_WINDOW_S`) so slow drift can't start one; baselines freeze while active. Regression fixtures: `tests/fixtures/kitchen_cooking_traces_2026_11.json.gz` (real recorded false starts + cooks) |
| `modbus.py` | modbus_connection only | `ParmairModbusClient`: thin adapter over a *borrowed* `ModbusUnit` — owns warm-up, retries, spacing, per-request timeout and error translation, but no socket. `create_client(unit)` factory is what tests patch |
| `coordinator.py` | HA | `ParmairCoordinator`: block reads, static-once reads, partial-failure tolerance (2 min, then the values are unknown), write + optimistic update + delayed verify-read, repairs, summer-auto evaluation |
| `config_flow.py` | HA | user → probe → confirm; options (scan interval, CO₂ offset, summer-auto source, re-detect). Borrows a temporary unit for both probe paths |
| platforms | HA | thin description-driven entity files over `entity.ParmairEntity` |
| `frontend/parmair-card.js` | JS | self-contained card + editor; registered from `__init__.py` (static path + Lovelace resource registry, best-effort). Renders in **shadow DOM** with the stylesheet injected once — a light-DOM `<style>` re-injected per render leaked rules to sibling cards and stalled dashboard paint (v0.2.1 fix); responsive stacking via ResizeObserver, NOT `@container` |

Rules:

- **Calculation/protocol logic goes in the pure modules first**, then gets
  wired into the coordinator. Never put decoding/planning logic in entities.
- Pure modules must stay importable without `homeassistant` installed;
  `modbus.py` may import only `modbus_connection`/stdlib.
  `homeassistant.components.modbus` (`async_get_unit` /
  `async_get_temporary_unit`) is imported **only** by `__init__.py` and
  `config_flow.py` — that is the whole HA-facing surface of the transport.
- Coordinator data is `dict[register_key, engineering value | None]`;
  entities read via `ParmairEntity.register_value` and MUST NOT talk to the
  client directly. Writes go through `coordinator.async_write` /
  `async_write_sequence` (they encode, optimistically update, and schedule
  the verify-read from `const.VERIFY_KEY`).
- Capability gating: an entity/register with `RegisterDef.capability` is
  created/polled only when `Capabilities.supports()` says so. When adding a
  register, decide its gate; probe-based gates read the sentinel at config
  time.
- Cooking detection is **event-driven**, not polled: the coordinator feeds
  external sensor state-change events — and `EVENT_STATE_REPORTED` for
  unchanged re-reports, or a steady sensor looks silent and trips
  `GAP_RESET_S` — into one long-lived `CookingDetector`
  and notifies its entities via the `SIGNAL_COOKING_UPDATE` dispatcher —
  never `async_set_updated_data` (cooking state lives on coordinator
  attributes, `coordinator.data` stays register-values only). Learned
  baselines persist in `Store` (`.storage/parmair_cooking_<entry_id>`).
  Auto-boost claims ownership only for boosts it started (write succeeds →
  claim; poll has shown the boost and then shows it gone → drop) so
  manual/CO₂ boosts are respected. It never claims over fireplace or manual
  speed, and a *user* write to `control_state`/`speed_control`/`power_state`
  drops the claim and any pending restore (the cooking glue's own writes go
  through `_async_write_pairs(user=False)` so they don't self-invalidate).
- Writes: `async_write`/`async_write_sequence` hold a coordinator
  `_write_lock` (sequences are atomic; polls don't take it). Every write and
  verify-read bumps a sequence counter and stamps its keys; a poll keeps the
  current value for any key stamped after its block's read began, so an older
  block read can't undo an optimistic write. A `control_state` write also
  optimistically patches `boost_active`/`fireplace_active`. Verify-reads batch
  every pending block (one read each) rather than the last key only.
- **A read right after a write may be too early** (`write_hold.py`): the unit
  answers with the old value for up to a bit over 1 s. Every read, poll or
  verify, goes through `WriteHolds.settle`, which drops only values from *before*
  the write and only for `HOLD_S`. Never compare with "not the written value":
  automations set a manual speed seconds after a boost, and that has to show at
  once. The fake unit in `tests/ha/conftest.py` has a `lag` for this.
- An unknown register (`None`) neither raises nor clears a repair and never ends
  a boost claim. `restore_control_state` returns home then, not away.
- An entity class that overrides `async_added_to_hass` must also define
  `async_entity_id_changed`, or a rename removes and re-adds the entity (and
  Core drops that path in 2027.11). `tests/ha/test_rename.py` checks all of them.
- Write states only for real changes: noisy values get a `deadband` in their
  description, and `cooking_detected` ignores the score signal.
- Repair issue ids are per entry (`coordinator.issue_id(base, entry_id)`; the
  base stays the translation key). `async_remove_entry` deletes them, the
  cooking `Store`, and — with the last entry — the Lovelace resource.

## Write semantics (verified on the real unit)

- Fan speed: write `speed_control` (1187): 0=AUTO, 1=stop, 2–6 = manual
  speed 1–5 (manual flips `control_state` to 9).
- Presets: write `speed_control 0` **then** `control_state` (1185)
  1=away/2=home/3=boost/4=fireplace.
- Power: write `power_state` (1208) 2=start, 1=stop (state 0/3 = off/on).
- Boost/fireplace switches turn off by restoring home (2) or away (1) based
  on `home_state`.
- `home_speed`/`away_speed` (1104/1105) store raw 0–4 = displayed speed 1–5;
  the number entities add/subtract 1.
- Filter button writes today's date into 1086–1088 then `filter_state = 1`.

## Dev workflow

The `uv.lock` environment is for development and tests only: Python 3.14.10 and
Home Assistant 2026.12.3, selected by an explicit uv override because
pytest-homeassistant-custom-component 0.13.375 pins HA 2026.10.4. Core's own
SQLAlchemy goes with it, and habluetooth is held at Core's version because the
plugin doesn't pin it and 10.x breaks every test. Root conftest loads Home
Assistant and the plugin only when both are installed; otherwise pure tests
remain runnable without Home Assistant. The compatibility shim for the plugin's
removed logger helper raises if called.

```bash
uv sync --locked
uv run pytest -q                        # full suite
uv run pytest tests/test_registers.py  # pure only, no HA needed
uv run pytest --cov=custom_components/parmair --cov-fail-under=90
node --test tests/test_card.mjs         # the card
uv run ruff check . && uv run ruff format . && uv run mypy
tools/test_core.sh 2026.11.0            # another release, or "latest"
```

CI also runs the tests on the oldest supported release (`hacs.json`) on every
push and on the newest one every Monday. A test fails when Core announces in the
log that something this integration uses will be removed (`no_deprecated_core_use`).

`pyproject.toml` and `uv.lock` mirror core's `homeassistant/components/modbus/manifest.json`
pins (`pymodbus`, `modbus-connection[tmodbus]`, `tmodbus`): tests run with
`skip_pip`, so nothing installs them for us even though `dependencies:
["modbus"]` makes HA import that component. Bump them in lockstep with core.

## Testing conventions

- **Pure vs HA split**: `tests/test_*.py` are pure (plain pytest; modules
  loaded directly or through the isolated `_parmair_unit` namespace. Root
  conftest loads HA and its plugin only when both are installed).
  `tests/ha/test_*.py` use `pytest-homeassistant-custom-component`; the
  `auto_enable_custom_integrations` autouse fixture lives in
  `tests/ha/conftest.py`.
- HA tests never touch a real Modbus stack: they patch
  `custom_components.parmair.modbus.create_client` to return the
  `FakeModbusClient` from `tests/ha/conftest.py`, seeded with
  `rexo120_bank` — **register values captured from the real device**. Keep
  that fixture realistic; when live behavior surprises you, encode the truth
  there and regression-test it. The autouse `mock_modbus_borrow` fixture
  additionally stubs `async_get_unit` / `async_get_temporary_unit`, keeping the
  suite off core's connection registry; the few tests that want the real borrow
  nest their own `patch` over it.
- `tests/test_modbus.py` is pure but drives `modbus_connection`'s own
  `MockModbusUnit` (a third-party package, like pymodbus was — the pure/HA
  split is about `homeassistant`, not about dependencies). Prefer it over a
  hand-rolled double: the fidelity is then the library authors'.
- After `async_fire_time_changed`, call `hass.async_block_till_done()`
  before AND after. Coordinator-driven cycles in entity-less tests need
  direct `coordinator.async_refresh()` (the polling timer only runs with
  listeners).
- Coverage gate: 90 % (CI enforces).

## Releasing a version

**Minimum Home Assistant: 2026.11** (CI runs the tests on exactly that release),
declared in `hacs.json`. Bumping it is a breaking change for HACS users on
older cores — HACS withholds the update rather than breaking them.

HACS reads both `manifest.json` and GitHub releases; a release is 4 steps:

1. Bump `"version"` in `custom_components/parmair/manifest.json` (SemVer).
2. Commit to `main` (`Area: short description (vX.Y.Z)`).
3. `git push origin main`.
4. `gh release create vX.Y.Z --title "vX.Y.Z — description" --generate-notes`
   — the release creates the tag; local `git tag` lags, use
   `gh release list` to see the real latest.

## Conventions

- `strings.json` and `translations/en.json` **must stay byte-identical**; no
  URLs inside translation strings (hassfest rejects them).
- Entity naming: `_attr_has_entity_name = True`,
  `unique_id = f"{entry_id}_{key}"`, `translation_key = key`; names live in
  `strings.json`. The fan uses `_attr_name = None` (takes the device name).
- Comment the *why*, not the *what*; docstrings on modules/classes/public
  functions.
- Don't commit secrets. Diagnostics redact the host via `async_redact_data`.

## Branding / icon

Home Assistant 2026.3 and newer load the bundled integration icon from
`custom_components/parmair/brand/icon.png` (256 × 256) and
`icon@2x.png` (512 × 512). The high-resolution artwork is kept at
`brands/icon-master.png`; `brands/icon.svg` remains as legacy artwork.
The root `brands/` directory is not the integration's runtime asset location.

Local branding requires no submission to `home-assistant/brands` and no
manifest icon override. Older Home Assistant versions retain their existing
icon fallback; this cosmetic update does not raise the supported HA minimum
in `hacs.json`. The current HACS brand validator accepts the bundled
`brand/icon.png`, so the validation workflow no longer ignores `brands`.

## Open on-device verifications

Interpretations still to confirm against the live unit when convenient (all
flagged in code comments where relevant):

- Whether writing `filter_state = 1` alone would make the unit stamp
  `FILTER_*`/`FILTERNEXT_*` itself (we stamp the change date ourselves and
  expect the unit to recompute the next-change date from the interval).
- `heater_type = 2` semantics (assumed "none"; spec names only 0=water,
  1=electric).
- Whether `control_state` writes alone exit manual speed mode (we always
  pre-write `speed_control = 0`, which is safe either way).

## A core `modbus:` YAML hub does NOT share our connection (settled 2026-09-03)

Answered definitively, from source rather than observation: the YAML path
(`ModbusHub` in `homeassistant/components/modbus/modbus.py`) constructs its own
pymodbus client — `self._client = self._pb_class[self._config_type](**self._pb_params)`
— and never touches `connection.py` or `async_get_unit`. So a `modbus:` YAML hub
pointed at our host:port is a **second, independent TCP client**, exactly the
condition that corrupts this controller. The sharing in v0.5.0 only applies
between integrations that borrow through `async_get_unit`.

So README's "remove any other Modbus poller" warning **stays as written** — it
covers a YAML hub too. Do not soften it.

Tested live anyway (one holding register, 30 s scan interval, alongside our 10 s
poll): 7 min with no corruption, `block_failures`/`link_drops` both 0. That is
*not* evidence of safety — the YAML hub issued ~14 requests against our ~1 500,
so the collision probability was tiny, and the documented cross-talk is
intermittent. Bringing a YAML hub up also needs a restart: `modbus`'s
`async_setup` returns early when `modbus:` is absent, so `DATA_MODBUS_HUBS` is
never created and `modbus.reload` refuses ("Modbus cannot reload, because it was
never loaded").

## Poll-cycle timing (measured live, 2026-09-03, v0.5.0)

- **A healthy full cycle takes ~1.53 s** for the 6-block plan: 5 inter-request
  gaps × `INTER_TRANSACTION_DELAY` (1.5 s) plus ~30 ms of actual response time.
  So the controller answers fast and the pacing dominates the cycle.
- That also settles how the library paces: `message_spacing` is **end-to-start**
  (`Pacer` stamps `_last_finished_at` *after* each request completes), so raising
  `INTER_TRANSACTION_DELAY` adds its full value per request, not per slot.
- Headroom check: 1.53 s against a 10 s scan interval. `INTER_TRANSACTION_DELAY`
  could roughly quintuple before a cycle overran the interval.

## Outage timing

**Current (unreachable-link fast-fail; predicted, not yet measured live):** the
first block of a failed cycle still spends its full retry budget (~32 s, see
below), fails at the warm-up, is flagged `link_unreachable`, and the other 5
blocks are marked failed without I/O. So a fully-failed cycle takes **~32 s**
instead of ~189 s, and with the scan interval re-armed after each cycle,
`ISSUE_CONNECTION_LOST` (still 5 consecutive full failures) should surface
**~3.5 min** (5 × (32 + 10) s) after the unit goes unreachable instead of
~16.5 min. `block_failures` still grows by 6 per failed cycle. A cycle
straddling the drop can now also end up a *full* failure (if the first block to
hit the dead link finds it unwarmable), which shortens the lag in
`last_successful_update`. Re-measure with the block below before relying on
these numbers.

### History: measured live, 2026-09-03, v0.5.0 (before the fast-fail)

Blocking the unit at the network level for 16 min and restoring it confirmed the
recovery path end to end, and measured something worth knowing before touching
`REQUEST_TIMEOUT`, `RETRY_BACKOFF` or `CONNECTION_LOST_THRESHOLD`. The per-block
figures still hold; the per-cycle and repair-lag figures are what the fast-fail
changed:

- **A fully-failed poll cycle takes ~189 s**, not one scan interval. Per block:
  3 attempts × (2 warm-up reads × `REQUEST_TIMEOUT` + `WARM_UP_PAUSE`) plus
  `RETRY_BACKOFF` ≈ 32 s, × 6 blocks. The scan interval is irrelevant while
  failing — the cycle itself is the bottleneck.
- So `ISSUE_CONNECTION_LOST` (5 consecutive full failures) surfaces **~16.5 min**
  after the unit goes unreachable, not the ~50 s a 10 s scan interval suggests.
  Verified: blocked 07:16:55Z → repair raised 07:33:23Z.
- A cycle straddling the moment connectivity drops is a *partial* success (some
  blocks answered, some didn't), so it stamps `last_successful_update` and does
  not count toward the threshold. Expect that timestamp to sit up to ~3 min
  after connectivity actually died.
- Recovery needs no reload and no repair-clearing logic of its own: restore at
  07:37:29Z → first clean cycle 07:40:36Z (the in-flight failed cycle drains
  first), repair auto-cleared, and `block_failures` **kept** its accumulated
  value — the proof that the entry did not reload. If that counter ever resets
  across an outage, something reintroduced reload-on-drop.
- Every failed block read fails at `read 1244/1` (the warm-up address), not at
  the block's own address: `_ensure_link()` short-circuits before `op()` is
  issued onto a link known to be down. That is the expected log signature —
  and exactly what `link_unreachable` now keys the fast-fail on, so expect a
  single such line per failed cycle rather than six.

## Shared Modbus connection (shipped in v0.5.0)

Since v0.5.0 the integration borrows its Modbus unit from the core `modbus`
integration rather than owning a pymodbus client — see the *Modbus contract*
section above for the invariants that come with it, and
<https://developers.home-assistant.io/docs/modbus/introduction/> for the
upstream contract. `pymodbus` is gone from our `requirements`; it arrives
transitively via `dependencies: ["modbus"]`.

Not done, and deliberately so: extracting `registers.py`/`capabilities.py` into
a standalone `parmair-modbus` PyPI package (the `trovis-modbus` pattern the dev
blog pitches). Phase 2 of
`~/.claude/plans/there-is-this-blog-compiled-spindle.md` sketches it. The
blocker for a *core* integration is that core cannot ship a Lovelace card, so
`frontend/parmair-card.js` would have to be split into its own HACS frontend
repo — weigh that before starting.
