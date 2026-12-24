# Two Bells user guide

[Project home](../README.md) · [Install](#install-it) · [Set up](#set-it-up) · [Use](#use-it) · [Coverage](#where-it-works) · [Troubleshoot](troubleshooting.md) · [Update](#look-after-it)

Two Bells shows local departures and works out when to leave home. **New here?** Choose where to run it, then follow the [setup wizard](setup-wizard.md).

## Install it

| I want to… | Start here |
| --- | --- |
| Put a departure board by the door | [Choose a display](displays.md#choosing-a-display) · [Install on a Raspberry Pi](install-pi.md) |
| Run the dashboard on a NAS or server | [Docker](docker.md) · [Synology](docker.md#synology-container-manager) · [QNAP](docker.md#qnap-container-station) · [Unraid](docker.md#unraid) · [TrueNAS](docker.md#truenas-scale) |
| Try the dashboard on my computer | [Mac or Linux desktop](desktop.md) |

A Pi can run the board, the dashboard or both. Docker and desktop installs run the dashboard.

## Set it up

1. [Claim the settings](setup-wizard.md#claim-the-settings) with the code on your board or in the log.
2. [Find your station and stops](setup-wizard.md#the-steps) and check the walk times.
3. [Get the keys you need](keys.md#which-keys-you-need), choose what to show and save.

To change things later, open [Settings](settings.md). You can [change stops](setup-wizard.md#running-it-again), [preview the board](settings.md#board) or [customise the dashboard](settings.md#dashboard).

## Use it

- **[Read the board](reading-the-board.md)** to check platforms, delays and when to leave. [Explore the HDMI pages](reading-the-board.md#the-hdmi-screen).
- **[Open the dashboard](dashboard.md)** to track departures, [plan a journey](dashboard.md#journeys), [check punctuality](dashboard.md#performance) or [set up a wall tablet](dashboard.md#wall-tablet-kiosk). [See a sample dashboard](images/dashboard-piccadilly-light.png).

## Where it works

- **Trains across Great Britain** use [National Rail Darwin](keys.md#rail-data-marketplace-live-departure-board).
- **[Buses in England](buses.md)** use BODS timetables and live positions. The Pi board can also use [TransportAPI](buses.md#transportapi-as-a-stand-in) where it has coverage outside England.
- **[Manchester Metrolink](trams.md)** shows scheduled times from TfGM.
- **[London](london.md)** has live Underground, DLR, tram, cable car and river bus times from TfL.

## Get help

- [Missing or outdated departures](troubleshooting.md#missing-or-outdated-departures) · [Blank or incorrect display](troubleshooting.md#board-and-screen) · [Dashboard problems](troubleshooting.md#dashboard)
- [Forgotten password](password.md) · [Settings won’t open](troubleshooting.md#settings-and-sign-in) · [All troubleshooting](troubleshooting.md)

## Look after it

- **Update** on a [Pi](install-pi.md#updating), in [Docker](docker.md#updating) or on a [desktop](desktop.md#updating). [See what changed](../CHANGELOG.md).
- [Back up or move your installation](backup.md) · [Remove Two Bells](uninstall.md)
- [Check Pi services and logs](pi.md) · [Edit config.toml](configuration.md) · [Command reference](commands.md)
- [What leaves your home](privacy.md) · [Network protection](security.md) · [Report a vulnerability](../SECURITY.md)

## For developers

[Contributing](../CONTRIBUTING.md) · [Architecture](architecture.md) · [Dashboard API](dashboard-api.md)
