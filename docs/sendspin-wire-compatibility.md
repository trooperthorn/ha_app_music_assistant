# Sendspin output delay wire compatibility

The image pins Music Assistant server 2.10.14, which pins aiosendspin 11.0.0.
The current Sendspin player v1 specification calls the player delay field
`output_delay_ms` and its command `set_output_delay`; aiosendspin 9.1.1 (the
release server 2.10.4 pinned) used the pre-rename `static_delay_ms` and
`set_static_delay`.

Up to server 2.10.4 the image carried a build-time patch,
`sendspin_output_delay_compat.py`, that backported the current spec into
aiosendspin 9.1.1. aiosendspin 11.0.0 and server 2.10.14 ship all of it
natively, so the patch was retired with the 2.10.14 pin:

- A `client/state` with `output_delay_ms` and `set_output_delay` parses, and a
  legacy `static_delay_ms` report is rewritten onto `output_delay_ms`.
- The role sends `set_output_delay` to a client that advertises it, falls back to
  `set_static_delay` (serialized with the legacy `static_delay_ms` key) for a
  legacy client, and sends no delay command to a client that advertises neither.
- Volume and mute are commanded only when advertised in `client/state`, while
  reported values apply even when read-only.
- A preferred audio `format` in `client/state` is applied when it is one of the
  client's declared formats; legacy `stream/request-format` remains available.
- Music Assistant shows the delay setting for either command
  (`_OUTPUT_DELAY_COMMANDS`) and re-syncs the volume and mute features when the
  advertised commands change.

`tests/test_patches.py::test_current_sendspin_output_delay_wire_is_native_in_pinned_aiosendspin`
keeps these guarantees against the unpatched pinned modules. The existing
`sendspin_static_delay` Music Assistant configuration key is retained, so saved
player settings do not need migration.

None of this makes an unsupported client adjustable. It also does not
change AirPlay or Squeezelite's signed `sync_adjust`, browser-local timing, or
the Cast receiver's separate saved delay. A real client must acknowledge its
new value through a later state report; acoustic alignment remains a live
device test rather than a conclusion from wire compatibility alone.

Source input has a separate latency boundary. See
[Sendspin source-to-output latency](sendspin-source-latency.md) for the
reported bridge diagnostics and the acoustic measurement procedure.

The read-only discovery endpoint reports manual and mDNS client hosts and
ports for troubleshooting. It strips URL user information, paths, queries,
and fragments, and replaces malformed manual entries with a placeholder so
configured tokens are not copied into diagnostics.
