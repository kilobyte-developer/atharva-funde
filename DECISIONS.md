# Decisions

## 01. The visit

Send the technician to **S07 (Riverbend Farm)**, not S05.

S07's anemometer was swapped for a different brand on 2025-03-26, same port,
and wind speed dropped from ~12.3±8.8 km/h to ~2.5±2.3 km/h overnight — a
different sensor scale, not weather. There's no overlap with the old cups
(they were thrown out cracked), so I can't back-calculate a conversion
factor from the data. That's the urgency: a reference reading taken now
still anchors the new sensor to something; a month from now there's just
more uncorrected data and no better chance of fixing it. First check: a
side-by-side reading against a handheld anemometer, and whether the new
vane's mounting angle matches the old one (wind_dir_deg hasn't been checked
for a bias).

S05's humidity sensor is also broken and still recurring, but it's a
part-swap fix any volunteer can do whenever — nothing about it gets harder
to fix next month, so it doesn't need to win the "next week" slot.

## 02. Your least certain call

S02's pressure correction. The single-tick jump at the swap time is about
+6.5 hPa, but the week-before/week-after mean difference is +12.3 hPa.
I corrected using something closer to the larger number, on the theory that
an uncalibrated board kept settling for a day after the swap — but I can't
rule out that most of that 12.3 is just a weather system passing through,
in which case I'm over-correcting. A neighboring station's pressure over
the same week would tell me how much of the gap is regional weather vs. the
sensor. Short of that, only a technician with a reference barometer at S02
actually settles it.

## 03. Where the AI was wrong

My first generic "something changed" detector flagged any channel whose
daily median moved more than one day's own std — sounded fine, ran clean,
and fired 311 times across 8 stations in 6 weeks. Most were just normal
multi-day weather trends, not faults. I noticed because that flag count is
obviously not "broken sensors," it's "anything that moves." Replaced it
with two narrower checks: a single-tick jump that then holds, and a
variance shift that stays changed for several days.

Smaller one: my first instinct for S05's humidity over 100% was to clip it
to 100. Wrong — readings of 101-105% mean the sensor is in an untrustworthy
regime for that whole window, not "basically fine, just over a cap." I
caught it re-reading the maintenance note, which was complaining about the
week's behavior, not individual values.

## 04. Next year

Keep: ranges derived from each station's own elevation/history, not one
fixed band for the network.

Drop: reading maintenance notes by hand. Fine for 11 entries, not for
thousands across 500 stations — I'd rather get structured event logs from
volunteers than parse free text at scale.

Refuse to automate: inventing a calibration number when there's no
reference reading to derive it from (the S07 case). That should always come
out as "keep, needs a field check," never a silently corrected value nobody
can verify at that scale.

## 05. By hand

S04 is at 105.146°W. Mean solar noon there: 105.146/15 = 7h 0m 35s behind
UTC, so 12:00 + 7:00:35 = **19:00:35 UTC**. Around the equinox the equation
of time is about -7 to -8 minutes, so true solar noon on 20 March 2025 is
roughly **19:08 UTC**.

Useful for: a clock sanity check with no data needed at all. If a station's
GHI peak were hours off from this estimate, that alone would flag a clock
problem before even opening its GPS log — which is how I first suspected
S06's clock fault, just confirmed properly there with GPS instead of this
rough estimate.
