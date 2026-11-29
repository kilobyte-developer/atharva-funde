# Decisions

## 01. The visit

I'd send the technician to **S07 (Riverbend Farm)**, not S05 even though S05's
humidity problem looks louder on paper.

Here's the reasoning. S07's anemometer was swapped on 2025-03-26 for a
different brand plugged into the same port. Wind speed mean/std goes from
12.3 ± 8.8 km/h before the swap to 2.5 ± 2.3 km/h after, in a single day, with
nothing similar happening at S04 or S06 over the same window. That's not
weather, that's a different sensor reading on a different scale. The problem
is there's no overlap period — the old cups cracked and got thrown out, so I
have no way to compute a conversion factor from the data alone. Every day
that passes is another day of wind data I can never properly calibrate,
because the reference (the old sensor) is gone for good. That's the part
that makes this urgent specifically *next week* and not "whenever" — a
five-minute side-by-side reading against a handheld anemometer right now
still gives something to anchor the new sensor to; a month from now there's
even less reason to trust that nothing else has drifted in between.

First thing the technician checks: hold a reference anemometer next to the
new one for a few minutes in steady wind and log both readings, so I get an
actual scale factor instead of a guess. Second thing: check whether the new
unit's wind vane is mounted at the same reference angle as the old one —
"same port" tells me the wiring matches, it says nothing about whether the
direction offset matches, and I haven't separately checked wind_dir_deg for
a bias yet.

Why not S05 (the second-best candidate)? S05's humidity sensor saturating at
100%+ is real and it is still happening as of early April, but it's a
"replace the part" problem — any volunteer with a spare RH sensor can fix it
whenever, there's no reference measurement that gets harder to obtain over
time. S07 is the one where waiting actually costs me something permanent.

## 02. Your least certain call

The one I trust least is my own correction for S02's pressure board swap.

I found a clean single-tick jump of about +6.5 hPa at 2025-03-21 17:20 (the
same afternoon the volunteer swapped the board). But when I compare the
7-day mean pressure before the swap (828.5 hPa) against the 7 days after
(840.8 hPa), the gap is 12.3 hPa, almost double the single-tick jump. So
which number is the actual sensor offset — 6.5, or something closer to 12?
If it's really 6.5, the rest of the gap is just a real pressure system
moving through that week, which pressure does all the time. If it's closer
to 12, the single tick I'm anchoring on undersells the jump, maybe because
the new board also drifted a bit further once it settled in over the first
day or two.

I ended up applying a constant close to the week-level gap rather than the
single-tick one, mostly because "it kept drifting for a day after the
swap" felt more physically plausible for an uncalibrated board than "it
jumped instantly and then weather coincidentally added another 6 hPa on
top." But I'll be honest, that's a guess dressed up as a decision.

What would settle it: a second station nearby reporting the same six-week
window would tell me how much of that 12.3 hPa gap is regional weather and
how much is S02's sensor. I don't have that in this pack. Short of that, the
only real fix is what the maintenance note already says is missing — someone
calibrating the new board against a reference barometer on site.

## 03. Where the AI was wrong

Two moments stand out.

The first was my own first pass at a generic "something changed" detector —
I had it flag any channel where the daily median shifted by more than one
day's own standard deviation, thinking that would generically catch sensor
swaps across all 8 stations without me hand-writing a rule per station. It
sounded reasonable and it even ran without errors. It produced 311 flags.
I pulled up a dozen at random expecting sensor faults and found slow
multi-day weather trends instead — a front moving through raises daily mean
pressure gradually across 3-4 days, and that alone crosses the threshold on
practically every station, every week. I noticed because 311 flags across
8 stations for 6 weeks is obviously not "something is broken," it's "my
rule fires on anything that moves." I ended up replacing it with two
narrower checks: one for a single-tick jump that then holds steady (which
actually matches what a sensor swap looks like), and one for variance
collapsing/expanding and staying that way for several days (which is what a
different-model instrument looks like, not a one-off abrupt step).

The second was smaller but I almost shipped it: for S05's humidity readings
sitting above 100%, my first instinct (and what a tool suggested) was to
just clip anything over 100 back down to 100, since humidity can't
physically exceed that. That's defensible-sounding, but it's wrong here —
values of 101 to 105% aren't the sensor reporting "basically 100%," they're
the sensor telling me it's in a regime (likely condensation on the
capacitive element) where I shouldn't trust *any* of its readings for that
window, including the ones that happen to read 97 or 98 right next to the
saturated ones. Clipping would have kept a bunch of equally untrustworthy
readings in the dataset just because they happened to land under 100 by
coincidence. I caught this by actually reading the maintenance log entry
again — "humidity says 100 all week when it's sunny" — and realizing the
volunteer's complaint was about the whole week's behavior, not individual
values crossing a line.

## 04. Next year

At 500 stations nobody is reading flags.csv row by row, so the checker has
to be more conservative about what it decides on its own, not less.

What I'd change: pressure ranges already come from each station's own
elevation rather than one fixed band for the whole network — that has to
stay data-driven, not hardcoded, or it breaks the moment station 501 sits at
a different elevation than the first 8. I'd also want the "variance regime
change" and "abrupt offset" detectors to look at a station against its own
recent history rather than fixed thresholds, since 500 stations will have
500 different baseline noise levels.

What I'd drop: reading every maintenance note by hand the way I did for 8
stations. That worked here because there were only 11 entries total. At 500
stations that log is going to be thousands of entries of inconsistent free
text, and I don't trust an LLM to reliably match "swapped the board, didn't
calibrate it" to the right timestamp and station without supervision. I'd
rather ask volunteers to log structured events (station, date, a category
from a short fixed list) than keep parsing prose at scale.

What I would refuse to automate: auto-applying a numeric correction when
there's no reference measurement to derive it from, which is exactly the
S07 situation. It would be easy to write a rule that assumes continuity and
guesses a scale factor from the ratio of means before/after. I won't do that,
because it would quietly fabricate a calibration number that nobody actually
measured, and at 500 stations nobody would be there to catch it going wrong
the way I caught it here by hand. Anything like that should come out the
other end as "keep, needs a field check," not a silently corrected number.

## 05. By hand

Station S04 is at longitude 105.146°W. Each 15° of longitude is 1 hour, so
the mean solar time there lags UTC by:

    105.146 / 15 = 7.0097 hours = 7h 0m 35s

So mean solar noon at S04 falls at 12:00 + 7h 0m 35s = **19:00:35 UTC**.

That's clock noon, not sun noon — the sun doesn't line up with a perfectly
even clock all year because Earth's orbit isn't a circle and its axis is
tilted, so there's a small built-in correction called the equation of time,
typically a few minutes either side depending on the date. Around the
spring equinox (late March) that correction is roughly -7 to -8 minutes,
meaning true solar noon lands a few minutes *after* the clock-noon estimate
above, so on 20 March 2025 the sun is highest over S04 at roughly:

    19:00:35 + ~0:07:30 ≈ 19:08 UTC

Useful for: it's a sanity check I can do without touching the GPS logs or
the data at all, independent evidence for whether a station's clock is
reporting real UTC. If S04's GHI were peaking at, say, 13:00 UTC instead of
somewhere around 19:00, that alone would tell me its timestamps are off by
roughly six hours before I even open the GPS file — which is effectively
how I caught S06's clock problem in the first place, just confirmed there
with the GPS cross-check instead of this rougher by-hand estimate.
