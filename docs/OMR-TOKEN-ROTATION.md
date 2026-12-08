# OMR admin token rotation

The MQTT-style router token in `openmptcprouter.vps.token` is a JWT signed by
`secret_key` in `/etc/openmptcprouter-vps-admin/omr-admin-config.json` on the
OMR VPS. Rotating `secret_key` and restarting `omr-admin` invalidates every
previously issued token.

## Hosts

- OMR VPS: `167.235.218.44`, SSH port `65222`, hostname `ubuntu-4gb-fsn1-1`
- Router: `mt6000.fips` (via `hermes-nvme`)

## Procedure

1. Back up `/etc/openmptcprouter-vps-admin/omr-admin-config.json`.
2. Replace `secret_key` with 32 random bytes (hex).
3. `systemctl restart omr-admin` and verify it is active.
4. Issue a new token for `sub=openmptcprouter` with the new secret.
5. On the router, set `openmptcprouter.vps.token` and commit. Do not print the
   token; use a mode-0600 temp file and remove it.
6. Verify:
   - token hash changed;
   - `openmptcprouter.vps.token_error=0`;
   - `openmptcprouter.omr.server=up`;
   - the default route is still via `tun0`.

## Result (2026-12-08)

```text
old token hash: 403e1feba306dc0b
new token hash: 0e36cf8b772258bf
token_error=0
omr_server=up
default via 10.255.220.1 dev tun0
```

The old JWT is invalid because the signing key changed. The tunnel stayed up;
the token is for the admin/config API, not the data path.

## Also exposed

The same inspection printed the “OpenMPTCProuter ADMIN API Server key” from
`/root/openmptcprouter_config.txt` and `users[0].admin.user_password`. That is a
separate admin credential. Rotate it if it was shared; it will invalidate admin
UI sessions. The router JWT rotation above does not change it.

## Safety

- Never print the JWT, admin key, or `secret_key`.
- Back up the config first; a failed restart leaves the admin API down but the
  tunnel intact.
- The router can re-authenticate with its configured password; a manually
  issued token is also valid.
