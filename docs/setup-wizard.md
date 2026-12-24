# First run and the setup wizard

[Two Bells user guide](user-guide.md) · [Troubleshooting](troubleshooting.md)

[First setup](#claim-the-settings) · [Walk through the steps](#the-steps) · [Change existing stops](#running-it-again)

Until it is set up, the board shows **Set me up** and the settings address, and the dashboard's address opens the settings. No `config.toml` is needed: the wizard saves everything for you.

## Claim the settings

1. Open the settings: `http://<pi name>.local:8091/settings` on a Pi, `http://<NAS name>:8091/settings` in Docker; a desktop opens it for you.
2. Claim them with a 6-digit code and a new password of at least 10 characters, not one of the most common (see [Password and reset codes](password.md)). On a Pi with the board running, the code shows on the board; otherwise it goes to the log.
3. The setup wizard opens.

## The steps

1. **Home:** type your postcode, or search for an address, and check the place it finds. A map is there if you want it, but every step works without one.
2. **Station:** pick from the stations nearest home, type another station's code, or choose no trains. Optionally, say where you usually go (like `MAN`) to show only trains calling there.
3. **Bus stops:** tick the stops you use, up to 10, from the 15 nearest home, within 1 km as the crow flies. Each gets a short label for the board; the letter on the stop's sign is suggested. For a stop further away, type its code in **Add a stop by its code** and press Enter or **Add stop**: the code on its sign or timetable, the one to text for its times (like `manatdaw`), finds a stop in and around home's county or city; its ATCO code (like `1800SB12341`, the last part of its page's address on [bustimes.org](https://bustimes.org)) finds one anywhere. It joins the list ticked, with how far it is from home, unless 10 are ticked already; a stop listed already is ticked instead. Looking a code up downloads the stop lists of the areas it could be in, so the wizard takes one every 5 seconds.
4. **Tram stops:** the 5 Metrolink stops and the 8 London Underground, DLR, tram and cable car stations and river bus piers nearest home, within 5 km as the crow flies. Wherever home is, **Find a stop by name** finds others, however far away: type 2 or more letters of the name, like `Victoria`, and up to 10 stops with it in their names join the list, those starting with it first. Tick up to 4, all Metrolink or all London, or none. They come from lists that come with the app, so finding them sends home nowhere. If the lookup fails and you already have stops saved, choose **Retry** or continue with the saved stops and walk times. You can check them before saving. See [Tram times](trams.md) and [London](london.md).
5. **Walk times:** worked out from the walking route to each; where the route can't be found, guessed from the distance and marked **Estimate**. Change any that are wrong. A place over an hour's walk away, like a tram stop found by name in another town, is left empty, marked **Over an hour**, so no time to leave is shown for it; type one if you like.
6. **Keys:** paste the [keys](keys.md) for the services you chose. Trains use the Rail Data Marketplace key and buses need a BODS key. The optional TfL key appears if you chose London stops or saved a TfL key before. Each box has **How to get this key** and **Test this key**. If you're waiting for rail access, choose **Carry on without the rail key**. Pasting a rail key cancels that choice. Until you add the key under **Settings > Keys**, both views prompt you for it in place of train times. The app skips train lookups until then. You can add keys for extra features on the Keys page too.
7. **Views** (a Pi only): the board, the dashboard, or both. The views on now are ticked at first: the board, on a new install. Docker and a desktop have only the dashboard, so they skip this step.
8. **What to show:** with two or more of a station, bus stops and tram stops, first which of trains, buses and trams each view you turned on shows, all ticked at first that fit; the board says how many its display has room for in its look and text size (see [Modes of transport](configuration.md#modes-of-transport)). Then, for each view, how much it shows beside the departures' times, which always show: **Just the times**, **The usual** (picked at first) or **Everything**. Each says what it adds. To choose item by item, use **What to show** on the settings' [Board](settings.md#board) and [Dashboard](settings.md#dashboard) pages, now or later; that is also where to choose which modes get leave times (the board's **When to leave**, and the modes **Next to catch** picks from); a preset picked here gives every mode leave times again.
9. **Check and save:** if you already have departures set up, check the list of changes above your choices. It flags stations and stops you would lose, changed stop labels and walk times, and views you would switch off. Go back to change anything before saving. With bus stops, saving first finds the bus companies serving them and builds their timetable, which can take a few minutes; leave the page open, or cancel. You can also tick **Also draw each bus line's route on the screen's map**, the route strips for the screen's bus page (slower to set up). Once the timetable is built, the roads for the dashboard's bus maps are found, for up to 5 minutes more, with a progress bar: press **Wait for the roads** to save once they are found, or **Carry on** to save now and let them finish on their own. Until then the maps draw straight lines between stops, and **Your place** on the settings' Overview says how far they have got. If they are stopped part way (the dashboard starting again with the new settings, say), the next timetable build, within the hour, finds the rest. Metrolink's timetable isn't built here: on a Pi its build starts once the settings are saved (see [Tram times](trams.md#how-the-timetable-is-kept)).

<p>
  <img width="49%" alt="Selecting Glossop station and trains that call at Manchester" src="images/setup-station.png">
  <img width="49%" alt="Checking the walk to Glossop station and two nearby bus stops" src="images/setup-walk.png">
</p>

## Running it again

Saving keeps your other settings: the look, rotation, text size and so on. **What to show** starts at the preset that matches what each view shows; where none does (you ticked items one by one, or it was set up before there were presets), **Keep what it shows now** is picked first, and keeps it as it is. Without a choice from this step (an older page still open, say), a new install gets **The usual**. Change anything else on the [settings pages](settings.md) afterwards. Choosing no trains, no bus stops or no tram stops switches them off (shown as **Off** on the Trains and buses page); running setup again and picking a station or stops switches them back on. **Change home, station or stops**, under **Shortcuts** on the Overview, opens the wizard again at any time.

**Changing only the stops, or only the station:** **Change stops only** and **Change station only** on the Overview (`/settings/setup/?step=stops` and `/settings/setup/?step=station`) open the wizard at that step, with today's choices ticked. The stops are the bus stops. If you have tram stops set up, you can remove the last station or bus stop and keep just the trams. To change tram stops, run the whole wizard or use **Tram stop codes** on the Trains and buses page. Then come the walk times, starting from the ones you have, the keys only if the one it needs isn't set, and **Check and save**, which saves only that part: home, the views, what they show and everything else stay as they are. Stops are found near roughly where home is, the position kept for the weather (to about 1 km), and your stops are listed even if they aren't near it; add any other by its code, as in the whole wizard (not when no home is saved), and for a search from home exactly, run the whole wizard. Keeping the same stops with the same labels needs no new bus company search. **Back to settings**, on the first step, returns to the settings.

## Where setup runs

[What leaves your home](privacy.md#setting-up) says what each step sends, and to whom.

The wizard is the one part of the settings that needs JavaScript. The rest works without it; with it, the settings pages also mark what you have changed and ask before you leave with changes not saved.

On a Pi, the wizard's lookups, key tests and bus company search run in a separate service, `twobells-fetch.service`, because the web server never connects out. The services exchange requests in memory. Saving writes your choices and any timetable to the [store](configuration.md#where-things-are-kept). See [How the web server is kept safe](security.md#the-fetch-service). In Docker and on a desktop, the lookups run in the server itself.

## Until it is set up

Until it is set up, the board never fails and restarts: the e-paper timer draws the page once and leaves it, and the screen keeps it up, checking every few seconds whether setup has finished. Either way, the board shows departures within a minute of being set up (a screen restarts itself first, which takes about 10 seconds).

To set it up without the wizard, see [Settings by hand](configuration.md#without-the-wizard).

---

[Getting your keys](keys.md) · [The settings](settings.md) · [Troubleshooting](troubleshooting.md) · [User guide](user-guide.md)
