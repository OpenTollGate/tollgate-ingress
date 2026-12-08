# Deploy the probe timer

The synthetic probe can run from a systemd timer. It is a normal unit pair, not
a daemon.

```sh
sudo install -m 0755 scripts/tollgate-ingress-probe.sh /usr/local/sbin/tollgate-ingress-probe.sh
sudo install -d -m 0755 /etc/tollgate-ingress
sudo install -m 0600 deploy/probe.env.example /etc/tollgate-ingress/probe.env
# edit the DB, service and URL; optionally set TOLLGATE_ALERT_COMMAND
sudo install -m 0644 deploy/systemd/tollgate-ingress-probe.service /etc/systemd/system/
sudo install -m 0644 deploy/systemd/tollgate-ingress-probe.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now tollgate-ingress-probe.timer
```

Check:

```sh
systemctl list-timers tollgate-ingress-probe.timer
journalctl -u tollgate-ingress-probe.service -n 20
```

The script exits 0 when at least one endpoint is healthy and 1 otherwise. The
optional alert command runs only on failure.
