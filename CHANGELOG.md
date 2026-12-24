# Changelog

## 0.7.1 — 2026-12-24

- **The boost and fireplace switches no longer flip back for a moment after a
  command.** The unit sometimes needs a little over a second to apply a write,
  and a read in that time still returned the old value. Such a value is now
  ignored for 6 seconds and the unit is asked again. Any other new value, such
  as a manual speed, still shows at once.
- **Values that can't be read any more become unavailable** after two minutes,
  with a repair notice that names them. They used to keep their last value for
  good. Notices about the filter or an alarm stay open while their values are
  missing, and ending a boost without a home/away reading returns to Home.
- **New repair notice for a CO₂ sensor that does not react**: when the value has
  hardly moved in a week, the transmitter or its wiring is faulty.
- Far fewer database entries: CO₂ is written when it moved by 10 ppm, and
  *Cooking detected* only when it changes. Its live details are now attributes
  of the *Cooking score* sensor.
- The card uses the entity list the page already has instead of downloading the
  complete one (several megabytes in a large installation) each time it opens.
- Renaming an entity no longer restarts it (required from Home Assistant
  2027.11).
- Requires Home Assistant 2026.11.

## 0.7.0 — 2026-11-27

- Cooking detection starts only on a fast rise, so slow drifts of the house air
  no longer start one. Particulate sensors use a noise floor of 3 µg/m³.

## 0.6.3 — 2026-11-11

- Add a redesigned integration icon with bundled 256 px and 512 px PNGs for
  Home Assistant 2026.3 and newer, plus the high-resolution source artwork.
- Retain legacy artwork and document the local branding locations.
- Enable the HACS brands check now that the integration bundles its icon.
- Keep the existing Home Assistant minimum and runtime behavior unchanged.
