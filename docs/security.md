# How the web server is kept safe

[Two Bells user guide](user-guide.md) · [Troubleshooting](troubleshooting.md)

What protects the settings site and the dashboard, and, on a Pi, what keeps the web server off the internet. To report a vulnerability, see [SECURITY.md](../SECURITY.md). [What leaves your home](privacy.md) says what each install sends out, and to where.

- [On every install](#on-every-install)
- [Addresses it answers to](#addresses-it-answers-to)
- [On a Pi: the web server can't connect out](#on-a-pi-the-web-server-cant-connect-out)
- [The network guard](#the-network-guard)
- [Checking the guard](#checking-the-guard)
- [The fetch service](#the-fetch-service)

## On every install

- **Home network only.** Only private, loopback and link-local addresses get in, and each request must name a local address or name (see [Addresses it answers to](#addresses-it-answers-to)), which stops DNS-rebinding pages. In Docker, the firewall matters too: see [Keep it on the home network](docker.md#keep-it-on-the-home-network).
- **Keep it behind your router,** with no port forwarded to 8090 or 8091, and don't put it behind a reverse proxy or a NAS's remote-access service either. The dashboard has no password, by design, and the settings sign-in is not meant to face the internet. The settings use plain HTTP on your home network, so use a password you don't use anywhere else.
- **Changing anything** needs a signed-in session, a form token and a same-origin check. A session ends 12 hours after its last use (opening a settings page yourself, typed, from a bookmark or from another settings page, or a save with the session's form token; never following the dashboard's **Settings** link or another site's, nor what a page left open fetches by itself, nor a page of another app on the same address fetching a settings page), a week after signing in at most, and at once on signing out or a new password. The dashboard itself only shows, and needs no password; its rules are in [the dashboard API](dashboard-api.md#access-rules-every-request).
- **Scripts.** The wizard under `/settings/setup/` is the only part of the settings that needs JavaScript. It serves a fixed list of files with set content types, and its JSON API needs the session, its form token in an `X-CSRF-Token` header, a same-origin request and a body under 16 kB. Its pages, and a signed-in visitor's settings pages, are the only settings pages whose Content-Security-Policy allows a script (`script-src 'self'`), as the dashboard's does for its own files: on the settings pages that is `/settings/settings.js` alone, which marks unsaved changes and connects to nothing. The sign-in, reset and first-claim pages allow none.
- **Guessing the password.** Wrong passwords lock a device out (over IPv6, by its /64, as a device can take any address in it), and many from all devices together slow every sign-in, so changing address gains a guesser nothing: the numbers are in [If you can't sign in](password.md#if-you-cant-sign-in). Being on the network is not enough to set a password: that needs a [one-time code](password.md#codes).
- **Slow or greedy clients.** A request's line, headers and body must all arrive within 15 seconds; its line and headers may come to no more than 32 kB, and its body to no more than the largest form's 64 kB, so 96 kB in all. Otherwise the connection is closed: past the time, unanswered; past a size, with a short answer saying so and nothing more of the request used. So a device sending huge headers can't use up the memory either. Closing on a device still sending can reset the connection and lose the answer on the way, so after any answer that leaves part of a request unread the server first waits up to a second for it to stop, throwing away no more than 64 kB more, and never past the 15 seconds. The server holds at most 48 connections at once, on both ports together, 16 of them from any one address, and at most 12 of the dashboard's event streams, 4 from any one address; a dashboard refused a stream updates every 30 seconds instead. So one device can't hold up the health check and every other page. Behind Docker Desktop or rootless Podman every device shows as one address and shares those: two browsers with the dashboard open fit, and a fifth dashboard tab updates every 30 seconds instead (see [Keep it on the home network](docker.md#keep-it-on-the-home-network)).
- **Two origins.** The dashboard (port 8090) and the settings (port 8091) are separate listeners, so separate origins to a browser: a script on the dashboard's page, were one ever to get past its Content-Security-Policy, can't read a settings page or its form token, nor post to the settings. On the dashboard's port, everything under `/settings` is a fixed page saying where the settings are, which reads no cookie, sets none and takes no form. The settings' port has none of the dashboard's pages, files, API or health check, and turns away what another site's page, or the dashboard's, sends it (by the browser's `Sec-Fetch-Site`), but for a link followed to one of its pages. Which a request gets is the port it came in on, never the address it names; the links between the two are made from the name you opened them at and the other's port. What this can't stop: a script on the dashboard's page could still sign you out, by shadowing or crowding out the settings' cookie (a browser keeps cookies by name, whatever the port), or draw a fake sign-in page on port 8090. Nor does any port keep the settings' cookie to itself: browsers keep cookies apart by name and address, not by port, so any other web server you reach by the same name (another app on a NAS, say) is sent the settings' cookie with requests to its own `/settings` paths, and one that was compromised could take your session. Keep other apps on another name, or another device, if that matters to you. A script on the dashboard's port can also set the form cookie the pages before signing in use; what stops it forging a sign-in, or a code request, from there is the Origin and `Sec-Fetch-Site` checks, not that cookie. Type the settings' address, or follow the dashboard's link, rather than trust a page that asks for the password. In Docker, ports published under other numbers make the links between the two go to 8090 and 8091; each still opens at its own address.
- **Keys** are never shown, not even in the settings. See [Keeping keys safe](keys.md#keeping-keys-safe).

## Addresses it answers to

The dashboard and the settings, on either port, answer only when the address in the browser is one of these:

- an IP address on the home network (such as `192.168.1.20`), but never `0.0.0.0` or another in `0.0.0.0/8`, nor `::`, which a browser sends to a server on its own computer when a page from the internet asks it to,
- a name with no dots (such as `glossop` or `nas`),
- a name ending `.local`, `.lan` or `.home.arpa` (such as `glossop.local`).

Any other name, such as `nas.example.com`, gets **Forbidden**, unless it is added to `allowed_hosts` in `config.toml` (the settings pages can't set it):

```toml
[dashboard]
allowed_hosts = ["nas.example.com"]
```

A name added there still only works from the home network: the visitor's own address is checked as well.

## On a Pi: the web server can't connect out

The server checks every visitor's address itself, and two layers in the Pi's kernel back it up, each covering both directions:

- **The unit's systemd IP firewall:** `IPAddressDeny=any`, with `IPAddressAllow=` the home network's ranges.
- **The network guard:** nftables rules for the web server and the fetch service (below).

Sign-in, lockout, the task limit and the two-at-a-time password checks apply whatever the kernel does.

## The network guard

- **What it is:** nftables rules for the web server and the fetch service, in `/opt/twobells/twobells-web.nft` (from `deploy/pi/twobells-web.nft`, owned by root). `twobells-guard.service` loads them as root at boot, before the web server starts (`nft -f`), and removes them as it stops.
- **How it finds the server:** the rules match the server's own connections by its cgroup, through a set that systemd fills. The web server's unit has `NFTSet=`, so systemd puts its cgroup in the set as the server starts and takes it out as it stops. The fetch service, the same user in another cgroup, still reaches the internet. The rules also drop connections to ports 8090 and 8091 from outside the home network.
- **No name lookups:** the web server may not send to port 53 or 853 (DNS, and DNS over TLS or QUIC), TCP or UDP, at any address, the router's and this Pi's own included, as a resolver there would carry the name out to the internet. Nothing the server does needs one. That rule leaves some ways open, as the guard only sees where the server's own packets go: a lookup through a resolver daemon on the Pi over a local socket (`AF_UNIX`, as with `systemd-resolved` and `nss-resolve`, which Raspberry Pi OS doesn't use out of the box) never reaches it; any other port on a host on the home network is still allowed; and on Bookworm's systemd 252 the set stays empty, so neither rule holds the server (below).
- **The fetch service listens on nothing:** its unit's `SocketBindDeny=` says so, and the guard backs it up the same way, through a second set, `fetch`, that its unit's `NFTSet=` fills. New connections to any of its sockets are dropped; the replies to its own requests still come in.
- **Installing it:** `install.sh` installs `nftables` for them, and `update.sh` installs it if it's missing. `sudo nft list set inet twobells_web web` shows the web server's set, and `… fetch` the fetch service's: an element while the service runs, none while it doesn't.
- **Check the guard on every Pi.** The [systemd IP firewall](https://man7.org/linux/man-pages/man5/systemd.resource-control.5.html) depends on BPF support. On a Pi Zero W the log can say "Preparation of BPF allow maps failed: Cannot allocate memory". The fetch service's `SocketBindDeny=` can also be unavailable. The nftables guard works independently of both.
- **The guard needs systemd 254 or later** for `NFTSet=`. Raspberry Pi OS Trixie has it. Bookworm has systemd 252, so the sets stay empty. If the systemd firewall also fails, nothing in the kernel stops the web server connecting out. Check [Network guard](#checking-the-guard) on the Overview after installation and updates.
- **Memory limits are separate.** If the Pi boots with `cgroup_disable=memory`, systemd cannot enforce the services’ `MemoryMax=` limits. Check `cat /proc/cmdline` even on newer models.
- The Pi web service keeps glibc's memory mapping threshold at 128 KiB to release large buffers between password checks and dashboard updates. Its memory limit stays at 128 MiB.
- **By id, not by path:** the guard matches the cgroup by the id systemd reads from the kernel. nft turns a path into an id by its folder's inode number, which on a 32-bit Pi isn't the kernel's id, so a rule by path never matches there.

## Checking the guard

If the guard can't load (nft missing, say), the web server starts anyway, as its own address check still turns away visitors from outside. It says so: `install.sh` and `update.sh` print a warning when the guard isn't holding the running server, and so does the server's log.

**Network guard**, under **On this device** in the settings' [Overview](settings.md#overview), says whether the server can connect out:

- **On:** something stops it, the guard or the systemd firewall.
- **Off:** nothing stops it. This counts as a problem. The server still turns away visitors from outside your home network itself. Run `sudo systemctl restart twobells-guard twobells-web twobells-fetch`, then look for the reason in `journalctl -u twobells-guard -u twobells-web`.
- **Can't tell:** the check couldn't see either way, most often because there was no route out yet, over IPv4 or IPv6 (Wi-Fi still connecting, say). This isn't a problem in itself; it checks again the next time the Overview is drawn.

The server checks when it starts, and again whenever the Overview is drawn, at most once a minute, by sending one empty UDP packet to `192.0.2.1`, an address kept for documentation that is never routed; with no IPv4 route it tries `2001:db8::1`, IPv6's documentation address, the same way. A guard refuses it at once, and the send never waits. **Checked** gives the time of the last check.

Something that flushes every nftables rule while the server runs, like `sudo nft flush ruleset` or `sudo systemctl restart nftables`, removes the guard until you run `sudo systemctl restart twobells-guard twobells-web twobells-fetch` or the Pi restarts. Restarting the guard alone loads empty sets: the web server and the fetch service must restart after it to be put back in. The Overview says **Off** the next time it checks, unless the systemd firewall still stops it.

## The fetch service

On a Pi, the web server's internet work runs in a separate service, `twobells-fetch.service`: the wizard's lookups, key tests and bus company search, and the dashboard's feeds. It goes out to the internet and listens on nothing.

- **Why:** the web server can't open a connection to the internet itself, which narrows what a flaw in it could do. It isn't a wall: the web server and the fetch service run as the same user, and the web server still tells the fetch service what to look up.
- **How they talk:** the web server passes each request through a private folder in the Pi's memory (`/run/twobells-fetch`), deleted as soon as it is read. Nothing from setup, not your home's position nor a pasted key, is written to the SD card as a file. Memory itself can reach the card if the Pi swaps to it (with `dphys-swapfile`, say), as with anything else the Pi is doing. Saved keys never go that way, as the fetch service reads them itself.
- **Priority:** the bus company search runs at a lower priority than everything else, so the board and the wizard's other lookups stay quick while it works.

In Docker and on a desktop, the lookups run in the server itself.

---

[Looking after a Pi](pi.md) · [What leaves your home](privacy.md) · [User guide](user-guide.md)
