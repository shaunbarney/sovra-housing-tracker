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

To follow prices every day, open the housing workspace in **Plugins**, enter the
area, choose **Buy** or **Rent**, and select **Track daily**. You can also type
**Track Abu Dhabi daily** in the Area box and press Enter. Review the time in
Sovra Schedules and choose **Save schedule**. The scheduler checks while Sovra is
running, including while the workspace is closed. Open the workspace to see the
results. **Pause** in Sovra Schedules stops background checks. For a one-off
look, use **Check prices**.

**Save** beside a home keeps it under **Your saved homes**. **Add a home yourself**
accepts sentences such as `save property Oak Cottage in Riverside at 420000`,
`save area Riverside value 450000`, `find in Riverside under 500000` and
`recommend`.
