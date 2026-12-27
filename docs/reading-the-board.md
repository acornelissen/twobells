# Reading the board

[Two Bells user guide](user-guide.md) · [Troubleshooting](troubleshooting.md)

For everyone in the house: what each line on the board means.

- [The station board look](#the-station-board-look)
- [The plain look](#the-plain-look)
- [The TFT look](#the-tft-look)
- [The split-flap look](#the-split-flap-look)
- [The bigger e-paper display](#the-bigger-e-paper-display)
- [The HDMI screen](#the-hdmi-screen)
- [When it checks](#when-it-checks)
- [Other things the board can show](#other-things-the-board-can-show)

The board adapts to three kinds of display.

| Display | Size | How it updates |
|---|---|---|
| Inky pHAT e-paper | small, 2.13" | Redraws only when something changes, by default at most every 2 minutes. Each redraw takes about 20 seconds and flickers. That's normal. |
| Waveshare e-paper | wide, 10.85" | Redraws on change. The extra width gives each train room for a platform. |
| HDMI screen | wide, 7.9" or 11.3" | Updates every second, with a running clock, countdowns, where each train and bus is, a second page showing where your bus is, and a platform clock page if you want one. |

Each mode of transport the board shows has a section of its own: trains, then buses, then trams where they are set up. A tram's row reads like a train's: its time, where it goes, and `sch`, as it comes from the timetable alone, with its stop's label first ("T: Bury") when you have two or more tram stops (see [Tram times](trams.md)). London's are live from TfL: the time it is expected, where it goes, its platform, and `Live` on e-paper or a countdown (`3 min`, `Due`) on a screen, with its line first ("Central: Epping") when the section has several, or else its stop's label when you have two or more stops (see [London](london.md)). A board showing one mode alone, because it is set to (**Modes of transport** on the settings' [Board](settings.md#board) page) or because only that one is set up, gives it all the room, with no empty section for the others. With two or three, they share the rows, each keeping at least one, as trains and buses do in the pictures here. How many a display has room for is in [Modes of transport](configuration.md#modes-of-transport). Each section says when to leave for its mode, unless that mode is unticked under **When to leave** on the Board page.

The words always carry the meaning. Colour and highlighting only back them up, so the board reads the same in black and white or to someone who is colour-blind.

## The station board look

This is the usual look: amber dots on black, like a railway station sign.

![The station board look on the Inky pHAT](images/phat-sign.png)

Buses and Metrolink trams are listed up to 7 days ahead, from their timetables. One more than 12 hours away has its weekday: `Mon 07:15`.

When all the feeds are up to date and there are no upcoming departures, the board shows a quiet platform. The station clock shows local time on HDMI and the time of the last redraw on e-paper. The sky changes at local sunrise and sunset when the board has a forecast, or at 07:00 and 19:00 otherwise.

When a feed stops updating and all rows are empty, the platform or clock stays in view. The caption changes to `Train times unavailable` for a train outage, or `Departure times unavailable` for several feeds. The footer names the affected feeds.

On HDMI, tick **Weather effects** on the [Board page](settings.md#board) for moving weather behind the scene and departures. **Lightning flashes** briefly lights the whole screen and turns the lettering black during storms. Both are off by default.

![A quiet platform above “No upcoming departures” on the HDMI bar screen](images/screen-quiet.png)

On HDMI, choose **Clock** under **When there are no departures** on the [Board page](settings.md#board) for a large digital clock instead. This choice is independent of the rotating [clock page](#the-clock-page).

![Large digital time above “No upcoming departures” on the HDMI bar screen](images/screen-quiet-clock.png)

If only one section is empty, a centred message such as `No upcoming trains` leaves the other departures in view. If the feed has stopped updating and there are no times left to show, the message reads `Trains: times unavailable`. A missing rail key gets its own prompt.

**Trains**

Each line reads: *which train*, *scheduled time*, *destination*, *status*.

| You see | It means |
|---|---|
| `1st 07:12 … On time` | The next train, running to time. |
| `Exp 07:49` | Running late; expected to leave at 07:49. |
| `Delayed` | Late, but no expected time yet. It stays on the board past its time until National Rail stops listing it. |
| `Cancelled`, on a highlighted bar | It isn't running. |
| `No report` | No live report for this train yet. Like `Delayed`, it stays until National Rail stops listing it. |
| `Bus: Manchester Piccadilly` | A rail replacement bus, running in place of the train during engineering works, in time order with the trains. Where the board shows platforms, it says `Bus` in the platform column instead. |
| `Ferry: Ryde Pier Head` | A ferry from the station's pier, which National Rail lists with the trains where one connects. Like a replacement bus, it says `Ferry` in the platform column where the board has one. |
| `Leave by 07:07` | Set off at 07:07 to walk to the station and catch the train above it. It sits under the first train you can still reach, so if the 1st is too soon, it moves down to the 2nd. |

**Buses**

Each line reads: *route*, *stop*, *destination*, *when to leave*, *when it goes*.

| You see | It means |
|---|---|
| `341 A Hyde` | Route 341 from stop A, going to Hyde. |
| `Leave by 07:16` | Set off at 07:16 to walk to that stop in time. |
| `07:41` | Live tracking says it's on time. For a bus starting at your stop (and the same journey at your later stops), that can be the bus coming in to work it, tracked on the journey before (see [Bus times](buses.md#how-bus-times-are-worked-out)). |
| `Exp 07:24` | Live tracking says it's running late and will leave at 07:24: the bus itself, or the bus coming in to work it, late enough to make it late. |
| `07:35 sch` | Timetable time only ("scheduled"): there's no live position for this bus yet, so it could be late. |
| `Cancelled`, on a highlighted bar | It isn't running. |

**Bottom line**

| You see | It means |
|---|---|
| `UPDATED 07:03` | When the board last changed. E-paper redraws when visible information changes. A change to a row that doesn't fit leaves this time alone. |
| `NOT UPDATING: BUSES`, highlighted | No new bus information has arrived for a while. What's shown is the last known, and may be out of date. The same applies to trains, and to trams (`TRAMS`); London's section is named as its heading is, like `UNDERGROUND` or `DLR`. |
| `RAIN FROM 07:00 (70%)` | Rain is likely (here a 70% chance) before you'd reach your next train or bus. Only shown when rain is likely; nothing on dry days. |
| `! DISRUPTION …` | A National Rail incident notice for the station, or, with London stops, a TfL line at them not running well. It sits on the left while it lasts, with `UPDATED` kept on the right, and goes when the notice is withdrawn. Where it doesn't fit, it's cut short with `…`. A rain warning sits there the same way; while there's a notice, the notice takes its place. |

![A rain warning at the bottom](images/phat-rain.png)

![A disruption notice at the bottom](images/phat-notice.png)

## The plain look

The same information in black on white, with red highlights. The words are the same as the station board look; only where some of them sit differs. Someone may have switched to it on the [Board page](settings.md#board) of the settings.

![The plain look on the Inky pHAT](images/phat-plain.png)

The differences:

| Plain look | Station board look |
|---|---|
| `Upd 07:03` in the top bar | `UPDATED 07:03` at the bottom |
| `Leave by 07:07 (07:12)` next to TRAINS: leave by 07:07 for the 07:12 | `Leave by 07:07` under the train |
| `Leave by` once, next to BUSES, over a column of leave times (`07:16`), so the destinations have more room | `Leave by 07:16` on each bus line |
| `Cancelled` on a black bar | `Cancelled` on a highlighted bar |
| `! NOT UPDATING` in the accent colour, next to TRAINS or BUSES | `NOT UPDATING: …` at the bottom |
| A rain warning or disruption notice in the top bar, in place of the title (on a screen, both, the rain warning beside the clock) | At the bottom |

The plain look shows 3 trains and 2 buses (3 buses on the 11.3" bar screen, which has the room), and fewer on the original, smaller pHAT, with a bigger **Text size**, or with trams too.

## The TFT look

On an HDMI screen only: white and yellow on black, like the newer station screens. It is the plain look's layout and words, with the times in bold yellow and each status in a coloured pill. Someone may have switched to it on the [Board page](settings.md#board) of the settings; e-paper doesn't offer it.

![The TFT look on the 7.9 inch HDMI screen](images/screen-tft.png)

- `On time` in a green pill, `Exp 07:49` or `Delayed` in a yellow one, and `Cancelled` in a red one. A cancelled train isn't on a highlighted bar: its pill says it. A bus running to time shows its time in white, with no pill, as does `07:35 sch`.
- The title in white and the running clock in yellow at the top, with a yellow line under them.
- `! NOT UPDATING` in yellow next to TRAINS or BUSES, a rain warning or disruption notice in place of the title, and everything else the [HDMI screen](#the-hdmi-screen) shows, as in the plain look.

The colours only back up the words: every pill says what it means.

![The TFT look on the 11.3 inch bar screen](images/screen-bar-tft.png)

## The split-flap look

On an HDMI screen only: white letters on dark grey tiles, each split across the middle, like the old flap boards at big stations. It is the plain look's layout and words, with the title, the clock and each row's time, destination, platform and status a letter a tile. The small words (TRAINS, BUSES, leave times, where a train is) stay in plain type between them. Someone may have switched to it on the [Board page](settings.md#board) of the settings; e-paper doesn't offer it.

![The split-flap look on the 7.9 inch HDMI screen](images/screen-flap.png)

- `Exp 07:49` and `Delayed` in amber letters, and `Cancelled` in black on amber tiles. A cancelled train isn't on a highlighted bar: its tiles say it.
- When a row's time, destination, platform or status changes, its tiles flip through to the new letters, as a flap board's do, in half a second. When the first train goes and the rows move up, each row flips to its new departure. The clock and the title change at once.
- On the 7.9" screen a destination keeps 19 letters before the little line of where its train is; a longer one, such as Manchester Piccadilly, scrolls, as a long notice does. The 11.3" bar screen keeps it whole.
- `! NOT UPDATING` in amber next to TRAINS or BUSES, a rain warning or disruption notice in place of the title, and everything else the [HDMI screen](#the-hdmi-screen) shows, as in the plain look.

![The split-flap look on the 11.3 inch bar screen](images/screen-bar-flap.png)

## The bigger e-paper display

The 10.85" display shows the same board with bigger dots and more room, so long destinations fit, and each train's platform shows (`Plat 1`). A rail replacement bus says `Bus` where the platform goes, and a ferry `Ferry`. Platforms aren't shown on the small display, where there isn't room. Nor are National Rail's route words, which the bigger boards show after the destination (`Manchester Piccadilly via Guide Bridge`).

| You see | It means |
|---|---|
| `Plat 2 (changed)` | The train's platform has changed since the board last checked: it was given another one before. It stays until the train goes. The plain, TFT and split-flap looks draw it in the accent colour too. |

![The station board look on the 10.85 inch e-paper](images/epaper-10in85.png)

## The HDMI screen

The screen can redraw every second, so it shows a bit more. **What to show** on the [Board page](settings.md#board) of the settings can leave any of it out but the times, and the board then draws the rest with no gap where it was: platforms, where each train and bus is, the calling-at line, disruption notices, the rain warning, the last bus, the bus page and the clock page, and station announcements, which are off until you tick them. **When to leave** there says which modes get leave times, on e-paper too.

Turn on **Keep departures in view** under **Display** on the Board page to pause the bus and clock pages when it is nearly time to leave. For a 07:12 train with a seven-minute walk, the departures stay on screen from 07:00 through 07:12. If the train runs late, the times move with it. A platform change also keeps the departures on screen for two minutes, even without a walk time.

Only rows that fit on the screen count. Cancelled services and sections marked “not updating” cannot pause the pages. The walk needs a time set and its mode ticked under **When to leave**. Platform changes count while **Platforms** is ticked. The board keeps checking for new times throughout.

![Departures on the 7.9 inch HDMI screen](images/screen-departures.png)

**Three modes:** a screen has room for trains, buses and trams together in most looks and text sizes ([Modes of transport](configuration.md#modes-of-transport) says which). Each has its section, with at least a row, and its own leave time.

![The TFT look on the 7.9 inch HDMI screen with three modes: the 07:12 train with its calling-at line, the 341 bus, and the 07:14 tram to Altrincham marked sch, each section with when to leave](images/screen-trams.png)

- **A running clock** in place of "Updated": at the bottom in the station board look, at the top right in the others.
- **Countdowns** in place of clock times: `Leave in 3 min` instead of `Leave by 07:07`, then `Leave now` in the last minute. They round down, so `Leave in 3 min` means you have at least 3 minutes, never less. From an hour up they say hours too: `Leave in 11h 25m`, and from a day up, days: `Leave in 1d 11h 25m`. In the plain look each bus line says its own countdown, with no `Leave by` next to BUSES.
- On the screen, a bus you can no longer reach on foot loses its leave time, rather than saying "Leave now".
- **Platforms**, as on the bigger e-paper display.
- **Calling at**, under the first train, as on a station's own screens: `Calling at: Dinting, Broadbottom, Hattersley, Godley and Manchester Piccadilly. This train is formed of 3 coaches.` It scrolls along its line (see below). **What to show**'s Everything has it and The usual doesn't, so tick **Calling at** if you want it. Stops the train no longer calls at are left out of the list and named after it (`Does not call at Hattersley.`), or alone when it no longer calls at any, the coaches are left unsaid when National Rail doesn't give them, a rail replacement bus says `This is a replacement bus.`, and a ferry `This is a ferry.` A cancelled train has no line. In the station board look it starts under the train's time, above `Leave in 3 min`, in smaller dots (capitals 5 dots tall, not 7), as the leave line under a train is on the 7.9" screen; in the plain, TFT and split-flap looks, under the destination, in smaller type. On the bar screen the station board look leaves out the dotted rule over the bottom line to keep its third bus. To get the calling points, a screen asks National Rail for the board with them, the same request with more in its answer. E-paper doesn't show it: it can't scroll.
- **Train signals** on Pi 4 and 5 HDMI screens or a local screen sharing a store with a [desktop dashboard](commands.md#train-describer-probe) can replace a train's strip with a report such as `2G43 near Dinting 18:26`. The clock is the report time. The usual strip can return once the report is five minutes old.
- **Where each train or bus is**, after its destination: a little line of its stops, as on the dashboard, then in words (`At Dinting`, `3 stops away`, or `On its way, 6 min` and then `Bus in, waiting` for a bus coming in to work a departure from your stop, `Waiting to start` at the same journey's later stops while it is in there). Trains say where they are only with a [Service Details key](keys.md#rail-data-marketplace-service-details); without one, only buses do. The line is solid up to your stop, which is the bigger one, and dotted after it; the train or bus is drawn over the line where it is, and not at all while the board doesn't know. The words say it all; the line only backs them up. A row the board knows nothing for, like a cancelled train or a bus with no live position, leaves the space blank.
- **How a line's room is shared:** the words always have room for `3 stops away`; then, on the bar screen, a bus's stop name for one like `Henry St A`; then the destination for a name like `Manchester Piccadilly` (a bus's `Ashton-under-Lyne`); then, on the bar screen, the stop name whole; then the destination for one like `Heathrow Terminals 2 & 3`, the words for one like `Left Manchester Oxford Road`, and the destination whatever is left. Anything longer than its room scrolls. In the plain, TFT and split-flap looks on the bar screen the little lines sit in one column down the board; on the 7.9" screen, and in the station board look on either screen, the trains' and the buses' each sit against their own section's columns, so the buses' leave times never cost a train its destination. On the 7.9" screen the words have little more than `3 stops away`, so longer ones scroll.
- In the station board look, a rain warning or disruption notice sits at the bottom left and the clock moves to the right. With both, they sit side by side: the notice on the left, the rain warning beside the clock. A dotted rule sets the bottom line off from the buses, as between trains and buses.
- **The last bus:** in the hour before the day's last bus from your stops goes, `Last bus 23:05` sits on the bottom line the same way, from the bus timetable. A disruption notice or a rain warning takes its place while there is one. In the plain, TFT and split-flap looks it takes the title's place in the top bar, as they do. E-paper doesn't show it.
- **Long text scrolls** rather than being cut short with `…`: a destination, a bus's stop name or route number, the calling-at line, where a train or bus is, a disruption notice or a rain warning too long for its space shows from its start for 2 seconds, moves slowly left (about 3 letters a second, a dot at a time in the station board look) until its end is in view, waits 2 seconds, then starts again. Each stays inside its own space, and text that fits never moves. E-paper can't animate, so it still cuts long text short; so does the screen with **Scrolling text** off on the [General page](settings.md#general) of the settings (`scrolling = false`). The split-flap look's tiles still turn.
- **Station announcements,** if you tick **Announcements** and the Pi has a speaker: the screen announces the next train, cancellations, delays and platform alterations in a station's words, as a wall tablet does. It starts no announcements in quiet hours or while the train times are out of date. See [Station announcements on a screen](displays.md#station-announcements-on-a-screen). E-paper doesn't speak.

### The 11.3" bar screen

The bar screen shows the same as the 7.9" screen, with one line for each train or bus. In the station board look its text is a third bigger, and `Leave in 3 min` sits on its train's line, between the platform and the status, rather than on a line of its own under it; the plain, TFT and split-flap looks keep their text size and use the extra width. Either way there is room for 3 trains, 3 buses and the clock, or fewer of each with trams too.

Each bus line also names its stop where other boards show its label: `341 Henry Street A Hyde` rather than `341 A Hyde` (in the plain look, rather than `A: Hyde`). The name comes from the bus timetable. It shows alone when none of your other stops has the same name, and with the label when two or more do, as Glossop's two Henry Street stops do. The names line up in a column as wide as the longest of your stops' names, as far as the room goes once the destination has room for a name like `Ashton-under-Lyne`; a longer name scrolls. In the station board look, on a screen or on e-paper, the route number column is as wide as the longest shown, from 3 characters to 4 (`N199`); a longer one scrolls on a screen and is cut short on e-paper. While the board doesn't know a stop's name (buses from TransportAPI, or before the timetable is built), that line shows the label, as before. The 7.9" screen keeps the label: a name there would leave too little room for the destination.

![Departures on the 11.3 inch bar screen](images/screen-bar.png)

### Where the next bus is

If it's set up (see [The bus position page](displays.md#the-bus-position-page)), the screen switches every 25 seconds: 15 seconds of departures, then 10 seconds of this page (then 10 of [the clock page](#the-clock-page), if it's on).

![The bus position page on the HDMI screen, with sample data](images/screen-bus.png)

- **Top line:** the bus you can still catch, and when it goes (`341 to Hyde … Exp 07:24`).
- **Second line:** when to leave, and how many stops away the bus is, counting your stop.
- In the plain, TFT and split-flap looks the top bar has the bus and the clock, and the second line says when it goes and when to leave (`Exp 07:24   Leave in 3 min`), with how many stops away it is.
- **The line of stops:** the stops the bus calls at before yours. Your stop is the highlighted one on the right (Henry Street in this sample); the bus is drawn on the road where it is now.

It also says:

| You see | It means |
|---|---|
| `Not yet past Bowland Road` | The bus is further back than the first stop shown. |
| `At your stop` | It's at your stop now. |
| `Position not updating` | Live positions have stopped arriving. Use the departure times instead. |

The page only appears while **Bus page** is ticked under **What to show**, the board is checking buses (see [When it checks](#when-it-checks)), and the next bus you can still catch is on a line set up for the page at that stop. Without a live position for it yet, it says `Not yet past …`.

### The clock page

Off unless you tick it: **Clock page** under **What to show** on the [Board page](settings.md#board) of the settings, or `"clock_page"` in `[board] show` in `config.toml` (see [What each view shows](configuration.md#what-each-view-shows)). Then, after the departures (and the bus page, when it shows), the screen shows a platform clock for 10 seconds: the screen goes round every 25 seconds, or 35 with the bus page too.

![The clock page on the HDMI screen](images/screen-clock.png)

It is drawn after the classic British platform clock, the same in every look: a white face with black batons for the hours and minutes, black hands, and a red seconds hand that moves on each second. Beside it are the time, like `07:24`, and the date, like `Friday 16 October`, in words. E-paper doesn't show it.

## When it checks

The board fetches new times during set windows, and once after it starts (below). Train times and the bus timetable cost nothing, so their windows can cover the whole day; if bus times come from TransportAPI instead (see [Bus times](buses.md)), its free limit means short windows, such as weekday mornings and early evenings. Outside the windows it keeps showing what it last knew, and doesn't say "not updating", because it isn't trying to; but a section already saying so as its window closed goes on saying so until a check succeeds, as nothing new has come since. Departures drop off once their time has passed, so the evening never shows the morning's buses. The windows are on the [Board page](settings.md#board) of the settings.

When you change a station, stops or destination filter, the board clears the old times for that section. It also clears saved times from older versions if it cannot tell which station or stops they belong to. This keeps the day's TransportAPI count. If you have used all your lookups, times from TransportAPI have to wait until tomorrow.

A screen that has just started (switched on, updated or restarted) marks each section "not updating" until its first check since the start succeeds. A Pi with no clock battery can start with its clock hours behind, and would otherwise take what it saved for new. In its window a section is checked when it is next due, so a section checked a minute before the start says "not updating" for a minute or so. Outside its window it is checked once straight away, so a start at night doesn't leave it saying so until morning; if that check fails, it says so until its window opens, and isn't tried again before then. That check waits for the section's **Check every** time since its last one, so a screen that keeps restarting doesn't ask every time. Buses from TransportAPI are never checked outside their windows, as its daily lookups are for them: after a start outside the bus windows, BUSES says "not updating" until the next check in them.

E-paper on a Pi does the same from when the Pi started: it runs afresh each minute, and keeps a note in memory, in `/run/twobells`, of what it has checked since, which the Pi empties as it starts. An update keeps the note, except the update from a release without it (0.5.3 or before): then the note starts afresh, as after a start. Each section says "not updating" until its next check: in its window that is within its **Check every** time (12 minutes for buses from TransportAPI), and outside it the one check straight away, except for buses from TransportAPI, which say so until their next window. Run by hand, outside its service, it has no such note and shows what it saved as ever.

Trams from the Metrolink timetable cost nothing too, so the board reads it every minute, 05:00 to midnight by default; London's are live from TfL, a call for each stop each minute (see [London](london.md#how-often-it-asks)).

On bank holidays trains and buses run a Sunday service, so the board treats them like Sundays: weekday-only windows are off, and windows that include Sundays apply.

## Other things the board can show

- **Set me up**, with the settings address (`<pi name>.local:8091/settings`; type it as shown, the browser adds `http://`; a long name wraps onto more lines on a small panel, so join them up): the app isn't set up yet. See [First run](setup-wizard.md).
- **Board off**, with the same address: the board view is switched off on the [General page](settings.md#general) of the settings. Nothing is fetched for it until it is back on.
- **A 6-digit code:** someone asked for one to set the settings password. It goes once it is used, or after 10 minutes.

---

[Board settings](settings.md#board) · [Displays](displays.md) · [Display problems](troubleshooting.md#board-and-screen) · [User guide](user-guide.md)
