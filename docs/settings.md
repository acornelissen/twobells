# The settings

[Two Bells user guide](user-guide.md) · [Troubleshooting](troubleshooting.md)

Open **Settings** from the dashboard, or go straight to `/settings` on port 8091. On a Pi or a NAS, use its address on your home network. A [desktop install](desktop.md) is local to that computer unless you enable network access. It uses the next free pair of ports if 8090 and 8091 are busy. The dashboard normally uses port 8090 and links to the settings site from `/settings` there too.

Sign in with the settings password. Your session ends after 12 hours of inactivity or one week after signing in, whichever comes first. Saving changes or opening a settings page directly, from a bookmark or from another settings page counts as activity. Following the dashboard's **Settings** link or leaving a tab open doesn't. When you sign in again, you return to the page you were on.

They are in pages by task, one tab each:

- **[Overview](#overview)** (`/settings`): whether everything is working, where your departures are for, the keys' state, and shortcuts. It only shows; nothing is changed here.
- **[Trains and buses](#trains-and-buses)** (`/settings/trains-and-buses`): the title, your station, bus and tram stops and the weather, which both views use.
- **[Board](#board)** (`/settings/board`): the board's own settings. Only while the board view is on.
- **[Dashboard](#dashboard)** (`/settings/dashboard`): the dashboard's own. Only while the dashboard view is on.
- **[Keys](#keys)** (`/settings/keys`): the keys, each in a small form of its own, saved and tested on its own.
- **[General](#general)** (`/settings/general`): the views, scrolling text and bank holidays, and the time zone.

A setting is on one page only. Each page's settings are in sections; a page with more than three lists them at the top, to jump to. The settings most people never change wait under **Advanced** at the end of their section: open it to see them. A section that is switched off says **Off** by its heading, and keeps its settings for turning it back on; one that isn't set up yet says **Not set up**, with a link to the [setup wizard](setup-wizard.md). Numbers have their unit beside the box; something set in `config.toml` only, like the display, is shown with where it is set, and can't be changed here (see [Settings by hand](configuration.md)).

To check your edits before saving, choose **Review changes** on Trains and buses, Dashboard or General. On Board, **Preview** also shows a picture. The list names changed text fields without repeating what you typed and shows which items a preset would turn on or off. The Keys page has no review. You can edit the form and check again.

Change what you need on a page, then press **Save changes** in the bar at the foot of the window, which also says when the changes take effect. As you go, each field you have changed is marked **Changed**, and the bar says how many changes aren't saved yet, like *2 unsaved changes*; put a field back as it was and its mark goes. Leaving the page, by a tab or by closing it, asks first while there are changes not saved. On the Keys page each key's form counts its own. In a checking time or quiet hours row, **Weekdays**, **Weekends** and **Every day** tick its days at once. These need JavaScript; without it the pages work the same, without the marks. The page then says what you changed, for example *Saved 2 changes: Title; Trains shown, 3 to 2* (never a key). If something isn't right, nothing is saved. A box under the tabs lists the problems, each named by section and field (for example *Trains – Station code*); click one to jump to it, where the error is shown in words. Nothing is saved either unless the settings then load in every view that is on, so a change for one view can't break the other. If your sign-in had run out, nothing is saved: the sign-in page says so, and takes you back to the page to make the changes again. A page opened before you last signed in (in another tab, say) can't save either: it says it was out of date, with a link to open it again.

What you save replaces what's in `config.toml`, including emptying a box: clearing *Only trains calling at* really does show every train again. Settings a page doesn't show are kept, like the bus companies and route strips setup found, the weather's location, and the other pages'.

## Overview

- If the dashboard can't start, why, at the top.
- **Health:** one line, **All working** or how many problems there are, as of the time the page was drawn, with **Reload** to look again; on a bank holiday, that the board checks at its Sunday times. While all is working the feeds wait behind **Show each feed**, so the rest of the page comes up; with a problem they show at once. Each feed, under **On the board** and **On the dashboard** when both views are on: trains, where each train is (with its key), the bus times from the timetable and the live bus positions (or, when the board's bus times come from TransportAPI, its buses with the lookups used today), the trams (from their timetable, or London's live from TfL, under that section's name on the dashboard), the weather, engineering works and bus disruptions (with their keys), and on a Pi the board's display and when it last redrew. For each: when it last updated, whether it is being checked now (or resting outside its checking times, or in the dashboard's quiet hours), the last error in words (on the dashboard's feeds, the plain sentence the dashboard itself says; the exact error is in the log), and, when something is wrong, what that means for you, like *The dashboard's train times may be out of date.* A feed not heard from yet says **Waiting**, which isn't a problem. On a Pi, **Network guard** under **On this device** says whether the web server can connect out to the internet, and when it last checked (in the board's time zone): **On**, **Off** (a problem: nothing stops it, though it still refuses visitors from outside your home network itself) or **Can't tell**. It checks when the server starts, and again when the page is drawn, at most once a minute. See [How the web server is kept safe](security.md).
- **Missing a departure?** shows the filters and row limits for each mode on the board and dashboard, when each view last updated and how many departures it received. A board can fit fewer rows than it asks for. Check **Your place** for timetable dates. The first bus service to expire may be just one route. Other routes can keep running.
- **Your place**, in names: the station, its walk, and the one trains must call at, like *Glossop (GLO), 12 min walk; only trains calling at Manchester Piccadilly (MAN)*; each bus stop with its name from the bus timetable and its walk, like *A: Henry Street, 5 min walk* (its stop code until the timetable has it); the bus timetable, saying **Not built yet**, or **Out of date** and why when it is due to be built again (a week old, your stops or bus companies changed, a timetable in it ended, or built by an older version, as after [an update](buses.md#after-an-update)), and how finding the bus maps' roads is getting on; with trams set up, each tram stop with its name and walk, and the tram timetable as the bus timetable's is (or, for London's, that the times are live from TfL, with no timetable to build); whether home is set (to about 1 km, for the weather); and whether the weather is on. Names come from the station list in the app and the bus timetable, so this page never asks the internet.
- **Keys:** each key the views on use, in one line headed by what it unlocks and saying what the Keys page says (TransportAPI's app ID and key share one line): **Saved, not tested**, **Works** or **Refused** with when it was last tested, **Not set** (with **Optional.** for a key that only adds to what works without it: where each train is, engineering works and TfL's), or **Needed for** what uses it (trains, buses, the board's buses). TfL's key shows only while London stops are set up. Keys are never shown. **Change or test keys** opens the Keys page.
- **Shortcuts:** **Change home, station or stops** runs the whole [setup wizard](setup-wizard.md); **Change stops only** and **Change station only** start it at that step, while bus stops or a station are set up; the stops are the bus stops, and the tram stops are changed by the whole wizard or under **Tram stop codes**. **Open the dashboard**, while it runs. **Wall tablet:** the address for a [tablet on the wall](dashboard.md#wall-tablet-kiosk), made from the name you opened the settings with, on the dashboard's port, like `http://glossop.local:8090/?kiosk`. Opened on the computer itself (`localhost`), the page says to use its address on the home network instead, as a tablet can't reach `localhost`.

![Missing a departure? The dashboard reached its ten-train limit and the board is outside checking times.](images/settings-diagnostics.png)

The version running is at the foot of every page.

## Trains and buses

- **Title:** the Plain, TFT and Split-flap looks use this in the header when there is no notice to show. The station board look leaves it out. The dashboard shows the part before `>` as its heading: Glossop, from `Glossop > Manchester`.
- **Trains**
  - **Show trains:** on or off. Off, no trains are shown or checked for; the rest of this section is kept, unchecked, for turning them back on.
  - **Station code:** 3 letters, like `GLO` for Glossop, with the station's name for the one saved. National Rail's station pages show it.
  - **Only trains calling at:** a station code, for example `MAN`, so only trains to Manchester show. Empty shows every train.
  - **Walk to the station:** in minutes, for the leave time. Empty means no leave time.
- **Buses**
  - **Show buses:** on or off, as for trains.
  - **Stops:** the stops setup found, by their label (the letter shown on the board), name and stop code, with **Change them with setup**, which starts the wizard at its stops.
  - **Walk to each stop:** a box for each stop, named by the stop and its label, like *Henry Street (A)*, in minutes. An empty box means no leave time for that stop.
  - **Only buses heading to:** optional, separated by commas, for example `Ashton, Hyde`. Empty shows every bus.
  - Advanced: **Stop codes**, one per line, written `LABEL = stop code`, for example `A = 1000DGHS0900`. Find stop codes on [bustimes.org](https://bustimes.org): the code is the last part of a stop page's address.
- **Trams** (Metrolink's or London's; see [Tram times](trams.md) and [London](london.md)). Until trams are set up, it says "Trams aren't set up. Pick tram stops with setup, or type their codes below." and has only **Tram stop codes**, written as below: typing some sets trams up, wherever home is. Then:
  - **Show trams:** on or off, as for trains.
  - **Walk to each tram stop:** a box for each, named by the stop and its label, like *Piccadilly (T)*, in minutes.
  - **Only trams heading to:** optional, separated by commas, for example `Bury, Altrincham`. Empty shows every tram.
  - Advanced: **Tram stop codes**, one per line, written `LABEL = stop code`, for example `T = 9400ZZMAPIC`, or TfL's code for a London stop, like `T = 940GZZLUBNK`; up to 4, all Metrolink or all London.
- **Weather** (once setup or `config.toml` gives a location; see [Rain warning set-up](configuration.md#rain-warning-set-up))
  - **Show the weather:** on or off. Controls the board's rain warning, weather effects and the dashboard's forecast.
  - **Warn of rain when the chance is at least:** choose 50% to get a warning at 50% or above.
  - **Location:** shown, not changed here: setup sets it from home.

Trains and buses, and trams where they are set up, can't all be off, or there would be nothing to show.

## Board

Choose **Preview** to see your edits on a sample board before saving. It uses your display size and selected look with example departures and walk times. The picture is upright regardless of mounting angle. Under it you can see how many rows fit in each section and how many are hidden. No live services are contacted and the display stays as it is. You can edit the form again and preview as often as you like. **Save changes** applies the settings.

![Previewing a change from Station board to Plain. One bus row will be hidden.](images/settings-preview.png)

How the board is doing is on the [Overview](#overview), under **On the board**: when trains, buses and bus positions were last fetched and whether it's checking now, the last error in words (keys are never shown), a note when bus times aren't coming from the timetable and live positions as they should (`From TransportAPI: …` or `Timetabled times only; live positions failed: …`), how many of today's TransportAPI lookups are used when bus times come from it, and when the display last redrew. **See how the board is doing**, at the top of the Board page, opens it. It's the first place to look when the board seems wrong.

- **Display**
  - **Look:** station board or plain, and on an HDMI screen also TFT, white and yellow on black (see [Reading the board](reading-the-board.md#the-tft-look)), and split-flap, white letters on flipping tiles (see [Reading the board](reading-the-board.md#the-split-flap-look)). E-paper isn't offered either, and refuses them in `config.toml` (`theme = "tft"` or `"flap"`).
  - **Rotation:** if the display is mounted upside down (or, for the screen, on its side).
  - **Weather effects** (HDMI only, off by default) animates the current weather behind departures, the quiet platform or the clock in the station board look. Clear skies, cloud, fog, rain, snow and thunderstorms all leave text and dividers clear. Set home in setup and switch on **Show the weather** in [Trains and buses](#trains-and-buses). Effects work without the **Rain warning** and share its forecast when both are on.
    - Rain falls straight down below 8 mph and diagonally from 8 mph. At 20 mph or with gusts of 30 mph, sweeping lines show the gusts. Tumbling leaves appear too, except during rain and thunderstorms.
    - **Lightning flashes** appears when you turn on weather effects. Tick it for an occasional full-screen flash during thunderstorms. The text turns black against the lit background. Leave it unticked (the default) for storms without flashes.
  - **When there are no departures** (HDMI only) lets you choose **Quiet platform** (the default) or a large digital **Clock** in the station board look. This choice applies when all sections have no upcoming departures. **Preview** uses sample departures, so it won't show this screen.
  - **Keep departures in view** (HDMI only, off by default) pauses the bus and clock pages from five minutes before you need to leave until departure, and for two minutes after a platform change. [Reading the board](reading-the-board.md#the-hdmi-screen) explains which rows count.
  - **Display:** which display `config.toml` sets. Changing it means switching services, so it's set there only.
  - Advanced: **Accent colour**, the look's own (amber for the station board, yellow for TFT and split-flap, red for plain) or another that stays readable on the look's background (a colour too faint on the background isn't offered); **Redraw at most every** so many minutes, e-paper only (lower means fresher but more wear and flicker; 2 is a good balance); **Text size**, the plain look only, 9 to 16 (11 is standard; bigger shows fewer departures on a small display).
- **Modes of transport** (while two or more of trains, buses and trams are set up and switched on): a tickbox for each of those, **Trains**, **Buses** and **Trams**, for which the board shows, each in a section of its own. A mode unticked isn't shown or checked for on the board, and the sections left take its room; the dashboard keeps its own choice. The page says how many modes the display has room for in its look and text size ([Modes of transport](configuration.md#modes-of-transport) has each display's). Once three are saved here, **Text size** offers only the sizes with room for them, and **Look** the plain look only at one of those, each saying why ("With 3 modes, the 7.9-inch screen has room for text up to size 12."). Until you save, the board shows every mode switched on, as many as fit.
- **What to show:** a tickbox for each thing the board can show beside the departures' times, which always show. Anything unticked isn't drawn, and leaves no gap. Those marked **Screens only** show only on an HDMI screen; e-paper ignores them.
  - **When to leave:** a tickbox for each mode set up, **Trains**, **Buses** and **Trams**: "Leave by 07:05" (or "Leave in 4 min" on a screen) for those ticked, and on the bus page for buses. Untick them all for none. Every preset ticks them all.
  - **Platforms:** each train's platform, a changed one marked, and its via words, on a display wide enough for a platform column.
  - **Where it is:** where each train and bus is, in words and a small strip (screens only).
  - **Disruption:** the station's disruption notices.
  - **Rain warning:** when rain is likely before you'd reach your train or bus.
  - **Last bus:** when the last bus goes, in its last hour (screens only).
  - **Bus page:** a page following the next bus in on its route, where setup has its stops (screens only).
  - **Calling at:** the first train's stops, scrolling under it (screens only).
  - **Clock page:** 10 seconds of a platform clock after the departures and the bus page (screens only; see [The clock page](reading-the-board.md#the-clock-page)).
  - **Announcements:** station announcements through the screen's speaker, with espeak-ng: the next train, cancellations and platform alterations, never in the quiet hours (screens only; it needs a speaker; see [Station announcements on a screen](displays.md#station-announcements-on-a-screen)). No preset ticks it.
  - **Fill in from a preset** ticks the boxes at once: **Just the times** (none of them), **The usual** (all but Calling at, the clock page and announcements) or **Everything** (all but announcements, which make sound in the room, so are on only when you tick them). Nothing changes until you save. Without JavaScript the presets are a choice, which saving applies in place of the ticks.

  Until you save this list, the board shows everything but the clock page and announcements, as it did before the list; a clock page switched on before (`clock_page = true`) stays on, and is ticked here.
- **Trains**, **Buses** and **Trams**, each (one not set up yet says **Not set up**, with a link to setup):
  - **Trains shown**, **Buses shown** or **Trams shown:** 1 to 6, 3 unless you change it. A display without the room shows fewer (see [Modes of transport](configuration.md#modes-of-transport)).
  - **When to check for trains**, **When to check for buses** and **When to check for trams:** each checking time is a row of its own: tick its days, and give it a **From** and a **To** time, 24-hour like `06:30`. A To earlier than its From runs past midnight: Friday from 22:00 to 01:00 runs from Friday night into Saturday morning. Two empty rows follow the saved ones for new times; leave a row empty to remove it. Outside these times the board shows what it last knew, without saying "not updating"; if it was already saying so as the time ended, it goes on saying so until a check succeeds. After the board starts (a power cut, an update) it checks once even outside them, except for buses from TransportAPI (see [When it checks](reading-the-board.md#when-it-checks)). Unless you change them, trains are checked Monday to Friday from 06:30 to 09:30 and from 16:30 to 19:30, and buses every day from 06:00 to 23:00 (with `source = "transportapi"`, Monday to Friday from 07:00 to 08:30 and from 17:00 to 18:00, to fit its daily lookups). Trams are checked every minute from 05:00 to midnight unless you change it: Metrolink's timetable costs nothing to read, and London's live times are a call to TfL for each stop, well within what TfL allows. In `config.toml` the same times are written like `Mon-Fri 06:30-09:30`: days can be `Mon-Sun`, `Sat,Sun`, `Mon-Fri`, or wrap round the week like `Fri-Mon`, and `Fri 22:00-01:00` runs past midnight. A saved time the page can't show as days and times is shown as it is, and has to be removed before the page saves.
  - Advanced: **Check every** so many minutes (2 for trains and buses, 12 for buses with `source = "transportapi"`, 1 for trams), and **Say "not updating" after** so many minutes (6 for trains, 30 for buses, 10 for trams). For buses, while TransportAPI is used (its source, or its keys saved for it to stand in for the bus timetable), **Most TransportAPI lookups a day** too: a hard limit on the board's lookups each day, 28 unless you change it. The free plan allows 30 a day, and each check costs one per stop.

## Dashboard

<img width="560" alt="Dashboard settings for modes of transport, departure limits and position strips" src="images/settings-dashboard.png">

- **Departures**
  - **Modes of transport** (while two or more of trains, buses and trams are set up and switched on): which the dashboard lists, one after another; it has room for them all. A mode unticked isn't shown or checked for on the dashboard. Until you save, it lists every mode switched on.
  - **Most trains listed** and **Most buses listed:** 10 trains and 15 buses at first, 1 to 20 of each; **Most trams listed**, 10 at first, while trams are set up. The first 5 show; the rest are behind **Show later departures**. A wall tablet shows 4.
  - **Position strips in each row:** on or off. On, each departure row has a small drawing of its stops with the train or bus where it is; off, the rows keep their words without it. Neither shows while **What to show** leaves out **Where it is**. A wall tablet never shows them.
  - Advanced: **Check for trains every** and **Check for buses every** so many seconds; **Check the forecast every** so many minutes; **Count trains as late from** and **Count buses as late from** so many minutes, for the punctuality history; **Keep punctuality history for** so many days (1 to 3650).
- **What to show:** a tickbox for each thing the dashboard can show beside the departures' times, which always show. Anything unticked isn't drawn, on a wall tablet too, and leaves no gap; the punctuality history keeps recording whatever is shown.
  - **Next to catch:** the departure to leave for next, with its countdown: a tickbox for each mode set up, **Trains**, **Buses** and **Trams**, for those it picks from. The lists keep their **Leave** column either way. Untick them all to leave it out; then, and whenever it has nothing to point at, the time and the weather now stand in its place, large (see [What's on it](dashboard.md#whats-on-it)).
  - **Where it is:** where each train and bus is, in its row (with its strip while **Position strips in each row** is on).
  - **Disruption:** disruption on your journeys, under Next to catch, its links on bus rows, and its announcements to screen readers.
  - **Weather:** the forecast, and the rain sentence under Next to catch, or the weather now beside the time in its place.
  - **Last buses:** when each line's last bus goes, under the buses and in a bus's details.
  - **Around here:** trains on the line and the map of nearby trains and buses.
  - **Remind me:** reminders to leave, from Next to catch and a departure's details.
  - **Calling at:** the first train's stops, under its row.
  - **Coaches:** a train's coaches, in its details.
  - **Punctuality:** "Often late" in a row, and a departure's punctuality and tracker record in its details.
  - **Performance:** the link to the [Performance page](dashboard.md#performance), with Delay Repay. Its address still works, and says it is left out.
  - **Fleet numbers:** which bus it is, in a live bus's details.
  - **Announcements:** **Announce** in a train's details, and a wall tablet's own station announcements.
  - **Fill in from a preset** ticks the boxes at once: **Just the times** (Next to catch alone), **The usual** (also Where it is, Disruption, Weather, Last buses, Around here and Remind me) or **Everything**; each ticks every mode for Next to catch. Nothing changes until you save. Without JavaScript the presets are a choice, which saving applies in place of the ticks.

  Until you save this list, the dashboard shows everything.
- **Quiet hours**
  - **When to stop checking:** rows of days and times, as for the board's checking times; 01:00 to 05:00 every day unless you change it. The dashboard stops checking for departures and the weather then, unless a browser has it open: a wall tablet keeps it checking, and dims to a [platform clock](dashboard.md#wall-tablet-kiosk). Leave every row empty to check all the time.

The same settings can go under `[dashboard]` in `config.toml`: see [The dashboard's settings](configuration.md#the-dashboards-settings).

## Keys

Each key has a small form of its own, headed by what it unlocks, with a label saying how it stands: **Not set**, **Needed for trains**, **Saved, not tested**, **Works, tested 10 Oct 10:42** or **Refused, tested …**. Keys are never shown, not even here. Each form saves, and tests, its own key only.

[Getting your keys](keys.md) says where to get each key, and [Where keys go](keys.md#where-keys-go) how the forms and their tests work.

## General

- **Views** (a Pi only): the board, the dashboard, or both. At least one stays on.
- **Scrolling text:** On, text too long for its line scrolls along it: the dashboard's calling-at line in the Dot matrix, TFT and Split-flap looks, and a destination, a bus's stop name or route number, the calling-at line, where a train or bus is, a disruption notice or a rain warning on a board's HDMI screen. Off, the dashboard shows two lines of the calling-at line, cut short with `…`, and the screen cuts long text short with `…`, as e-paper always does. The split-flap look's tiles still turn. Each browser also has a **Scrolling text** button beside **Look** on the dashboard that stops it there, but it can't start scrolling that this setting has turned off. With reduced motion set on a device, the dashboard never scrolls whatever this says. In `config.toml` it is `scrolling = true` (the default) or `false`.
- **Bank holidays:** trains and buses run Sunday times on bank holidays, so only checking times that include `Sun` apply then. Pick the part of the UK whose bank holidays to follow (England and Wales, Scotland, or Northern Ireland), or ignore them. Dates come from GOV.UK.
- Advanced: **Time zone**, like `Europe/London`, with every zone suggested as you type. Departures and checking times are in this zone.

## When changes take effect

- **E-paper:** within a few minutes (by default it never redraws more often than every 2 minutes: **Redraw at most every** on the Board page). Changing the look, accent colour or rotation redraws it too.
- **HDMI screen:** within a second. If you change the rotation, accent colour or time zone, the screen restarts itself, which takes about 10 seconds.
- **The dashboard on a Pi:** within a few minutes.
- **The dashboard in Docker or on a desktop:** the server starts again by itself within a few seconds to use the new settings. You stay signed in.

The save bar says which applies before you save.

Turning a view off doesn't stop or disable any service. The board shows **Board off** and fetches nothing; the dashboard's address opens the settings.

A few things aren't on these pages, such as the type of display and `allowed_hosts`: see [Settings by hand](configuration.md).

---

[First run and the setup wizard](setup-wizard.md) · [Settings by hand](configuration.md) · [Troubleshooting](troubleshooting.md) · [User guide](user-guide.md)
