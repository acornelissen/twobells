# ![Two Bells](https://raw.githubusercontent.com/acornelissen/twobells/main/docs/images/two-bells.png)

**Know when to leave.** Two Bells combines local departures with your walk to each stop. Run it at home on a Raspberry Pi, a NAS or a computer.

[Install](#install) · [User guide](https://github.com/acornelissen/twobells/blob/main/docs/user-guide.md) · [Latest release](https://github.com/acornelissen/twobells/releases/latest)

![Station board at Manchester Piccadilly. Leave now for the 07:38 train to Manchester Airport from platform 14, or in two minutes for the 192 bus.](https://raw.githubusercontent.com/acornelissen/twobells/main/docs/images/screen-bar-piccadilly.png)

Put a [departure board](https://github.com/acornelissen/twobells/blob/main/docs/reading-the-board.md) by the door, open the [dashboard](https://github.com/acornelissen/twobells/blob/main/docs/dashboard.md) on your phone, or use both. The dashboard lets you set reminders, track a bus and check which train will get you there on time.

![Dashboard showing a six-minute walk to the airport train, a bus two stops away and rain due at 08:00.](https://raw.githubusercontent.com/acornelissen/twobells/main/docs/images/dashboard-piccadilly-dark.png)

*Both views show the same sample morning at Manchester Piccadilly.*

## Install

| Run it on | What you get |
| --- | --- |
| [Raspberry Pi](https://github.com/acornelissen/twobells/blob/main/docs/install-pi.md) | An e-paper or HDMI board, the dashboard, or both |
| [Docker or a NAS](https://github.com/acornelissen/twobells/blob/main/docs/docker.md) | A dashboard for your home network |
| [Mac or Linux desktop](https://github.com/acornelissen/twobells/blob/main/docs/desktop.md) | The dashboard while your computer is running |

Open `/settings` on port 8091, or use the address printed on your desktop. The [setup wizard](https://github.com/acornelissen/twobells/blob/main/docs/setup-wizard.md) finds nearby stations and stops from your postcode and estimates the walk. You’ll need [free API keys](https://github.com/acornelissen/twobells/blob/main/docs/keys.md) for trains and buses.

Two Bells covers trains across Great Britain, buses in England, Manchester Metrolink timetables and [London services](https://github.com/acornelissen/twobells/blob/main/docs/london.md). The Pi board can also use [TransportAPI](https://github.com/acornelissen/twobells/blob/main/docs/buses.md#transportapi-as-a-stand-in) for bus times outside England, where available.

[Password help](https://github.com/acornelissen/twobells/blob/main/docs/password.md#from-the-command-line) · [Troubleshooting](https://github.com/acornelissen/twobells/blob/main/docs/troubleshooting.md) · [Privacy](https://github.com/acornelissen/twobells/blob/main/docs/privacy.md)

---

[Contributing](https://github.com/acornelissen/twobells/blob/main/CONTRIBUTING.md) · [Report a vulnerability](https://github.com/acornelissen/twobells/blob/main/SECURITY.md) · [MIT licence](https://github.com/acornelissen/twobells/blob/main/LICENSE) · [Data credits](https://github.com/acornelissen/twobells/blob/main/NOTICE.md)
