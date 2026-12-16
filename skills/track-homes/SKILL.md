---
name: track-homes
description: Use when someone wants to follow listings and asking price changes for an area each day, or save and compare homes they are considering.
metadata:
  sovra-title: Track home prices in an area
  sovra-example: Track Abu Dhabi daily and show me asking price changes
---

# Track home prices in an area

After the housing tracker plugin is enabled, open it from **Plugins** or
**Skills** with **Open workspace**. In **Track an area**, enter the area and
choose sale or annual rental listings, then click **Track daily**. The page's
housing chat also accepts `Track Abu Dhabi daily` and
`Track Abu Dhabi for rent daily`.

The daily scanner needs a configured daily listing feed with stable listing IDs. Use
**Connect the daily scanner** for setup instructions. Confirm that the
dashboard shows a completed scan before saying live tracking is active. If
the scanner is unavailable, the request stays saved and the page reports
that it is waiting or that the scan failed.

**Asking prices** shows the median observed asking price, scan coverage and
listing histories. Partial scans are marked. **Pause tracking** pauses future
scans for the selected watch and keeps its history.

In **Saved homes and notes**, the page chat also accepts
`save property Oak Cottage in Riverside at 420000`,
`save area Riverside value 450000`, `find in Riverside under 500000`, and
`recommend`. The recommendation uses the notebook's saved prices and area
values.
