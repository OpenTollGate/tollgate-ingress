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

## Shadowsocks key rotation (2026-12-08)

The Shadowsocks libev `65101` key was inadvertently printed while inspecting
the OMR server config. It was rotated immediately.

Files updated (both mode `0600`, they were `0644` before):

- `/etc/shadowsocks-libev/manager.json` → `port_key["65101"]`
- `/root/.shadowsocks/.shadowsocks_65101.conf` → `key`
- `/root/openmptcprouter_config.txt` → the “Your shadowsocks key” line

Procedure:

1. Generate a 32-byte **URL-safe** base64 key
   (`base64.urlsafe_b64encode(os.urandom(32))`). A standard base64 key
   containing `+` or `/` is rejected by `ss-server`.
2. Replace the key in both Shadowsocks files in place and chmod `0600`.
3. `systemctl restart shadowsocks-libev-manager@manager.service`.
4. Verify listeners on `0.0.0.0:65101` and `[::]:65101` and no
   `Invalid key` in the journal.

Result:

```text
new key sha256 prefix: 0904ee39ddc3
65101: LISTEN 0.0.0.0:65101, [::]:65101
config modes: 600 manager.json, 600 .shadowsocks_65101.conf
```

The MT6000 uses `shadowsocks-rust` on `65280`, not libev `65101`, so the router
was unaffected: `token_error=0`, `omr.server=up`, default via `tun0`. The old
key is invalid.

## Admin API key rotation (2026-12-09)

The “OpenMPTCProuter ADMIN API Server key” (`users[0].admin.user_password`)
was also exposed during the earlier inspection. It is now rotated:

- backup `/etc/openmptcprouter-vps-admin/omr-admin-config.json.bak.20261209T012829Z`
  (mode `0600`);
- generated a 24-byte URL-safe password, updated `users[0].admin.user_password`;
- updated the “ADMIN API Server key” line in
  `/root/openmptcprouter_config.txt`;
- stored the new key in `/root/openmptcprouter_admin_api_key.txt` (mode `0600`);
- restarted `omr-admin.service`.

Result:

```text
new admin key sha256 prefix: 523f3895ae67
omr-admin: active, listening 0.0.0.0:65500
config modes: 600 (config, summary, new key file)
```

Admin UI/API sessions are invalidated. The router authenticates as the separate
`openmptcprouter` user, so it was unaffected: `token_error=0`,
`omr.server=up`, default via `tun0`.

## Also exposed

The “OpenMPTCProuter Server key” and server username are the router's own
credentials (`users[0].openmptcprouter.user_password`). They were not rotated;
rotating them would require updating the router's
`openmptcprouter.vps.password` at the same time. The admin key rotation above
does not change them.

## Safety

- Never print the JWT, admin key, or `secret_key`.
- Back up the config first; a failed restart leaves the admin API down but the
  tunnel intact.
- The router can re-authenticate with its configured password; a manually
  issued token is also valid.
