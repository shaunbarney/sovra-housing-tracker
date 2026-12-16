---
name: track-homes
description: Use when someone wants to follow listings and asking price changes for an area each day, or save and compare homes they are considering.
metadata:
  sovra-title: Track home prices in an area
  sovra-example: Track Abu Dhabi daily and show me asking price changes
---

# Track home prices in an area

For a question about prices now, call the plugin's `check_prices` tool with the
area and `buy` or `rent`. Give the typical (median) asking price, how many homes it
is based on and a few examples, and name Listint as the source. If `complete` is
false, say it covers part of the homes. If the list is empty, say Listint has none
there and suggest a larger nearby area. Never fill in prices from memory.

To follow prices over time, send the person to **Plugins** or **Skills** →
**Open workspace**: type the area, choose **Buy** or **Rent**, then **Check prices**.
The page checks again when it is opened on another day. **Pause** stops that and
**Remove** forgets the area.

**Save** beside a home keeps it under **Your saved homes**. **Add a home yourself**
accepts sentences such as `save property Oak Cottage in Riverside at 420000`,
`save area Riverside value 450000`, `find in Riverside under 500000` and
`recommend`.
