# Housing tracker

Follow asking prices in an area, such as Abu Dhabi. The daily scanner keeps one
record per source listing ID and records price changes observed between scans.
The MIT-licensed tracker runs with Python 3.11 or newer, SQLite, and a browser
such as Firefox or Chromium. The dashboard also works as a Sovra workspace.

## Start tracking with free software

From a checkout of this repository, start the local browser dashboard.

```
python3 -m tracker serve
```

Open http://127.0.0.1:8765, enter **Abu Dhabi**, choose **For sale** or
**Annual rent**, and click **Track daily**. You can also type
**Track Abu Dhabi daily** in the housing chat.

Connect a local JSON file or public HTTPS listing feed.

```
python3 -m tracker run --feed /path/to/listings.json
```

Use **scan** in place of **run** to scan once. For a Linux systemd user session,
use **install-service** with the same feed to enable scanning at sign-in.
Stop automatic startup with **systemctl --user disable --now sovra-housing.service**.
The scanner works with the dashboard closed. After downtime it checks the
current Abu Dhabi calendar day when it next runs.

## Listing feed format

Use a feed your listing source makes available for this purpose. Publish local
updates by replacing the whole file. Set **observed_at** to the actual price
observation time. The scanner checks for data from the current Abu Dhabi
calendar day. The example below shows the format with sample data.

```json
{
  "format": "sovra-listing-feed/v1",
  "source": "example-agency",
  "observed_at": "2026-12-15T21:15:00Z",
  "coverage": [
    {"area": "Abu Dhabi", "purpose": "buy", "complete": false},
    {"area": "Al Reem Island", "purpose": "buy", "complete": true}
  ],
  "listings": [
    {
      "id": "AB-123",
      "title": "Two-bedroom apartment",
      "purpose": "buy",
      "price_aed": 850000,
      "areas": ["Abu Dhabi", "Al Reem Island"]
    }
  ]
}
```

- Keep the source and listing IDs stable across updates.
- Declare each area and listing type the feed covers, including scopes with zero results.
- Use **rent** for annual rentals and include **"rent_period": "year"** on those records.
- Set **complete** to false for a sample.
- The feed accepts up to 8 MiB of UTF-8 JSON. A public URL must serve the feed directly over HTTPS.

A live, free Abu Dhabi feed with individual listing IDs is still needed.
EstateIQ publishes daily aggregate prices and yields by district.
[EstateIQ open data](https://estateiq.ae/data)

### UAE agency XML

For an agency syndication feed with a Gulf-time update stamp and listing count,
pass `--xml-source` with a stable ID of your choice. Use the same ID on future
runs to keep the price history connected. The reader uses residential sale
prices and annual rents and shows one agency's inventory as a sample.
Use a `last_update` timestamp such as `2026-12-16 08:30:00` in Gulf time.

```sh
python3 -m tracker run --feed /path/to/listings.xml --xml-source example-agency
```

## Read the dashboard

- See median asking prices in AED and the dates and coverage of individual scans.
- A hollow point marks a sample. Sale and annual rent have separate watches.
- **Recent listings** shows unique listings and their last observed prices.
  Expand **Price history** to see changes. Overlapping areas share one listing
  and one price history.
- Missing or failed scans leave previous observations available. Pause a watch
  from the dashboard to stop future scans.
- Data lives under **~/.sovra-housing** by default. The database keeps the full
  history and the dashboard shows a preview.
- Under **Saved homes and notes**, use the housing chat to save a property or an
  area value, find matches and ask for a recommendation. For example, type
  **save property Oak Cottage in Riverside at 420000**.

## Optional Sovra workspace

The standalone route above uses free software. SovraHarness is separately
licensed under its source-available license.

In Sovra, use **Plugins → Add from folder** and select this checkout. Review the
package, turn it on and choose **Open workspace**. To sync the watch settings,
pass **--with-sovra** before the scanner command. For a local-folder install,
pass **--plugin-id io.github.local.<folder-name>** before the scanner command as
well, using the plugin's ID. Automatic refresh uses the companion snapshot
bridge. **Connect the daily scanner** also offers to open a saved snapshot.
[License for SovraHarness](https://github.com/Sovra-AI/SovraHarness/blob/main/LICENSE)

## Local checks

```sh
python3 tools/update-workspace.py --check
python3 -m unittest discover -s tests -p 'test_*.py'
node --test
```

With Python Playwright and its Chromium browser installed, run the standalone
browser test and save a preview.

```sh
python3 tests/standalone.py --screenshot /tmp/housing-check/dashboard.png
```

The tracker source is available under the [MIT License](LICENSE).
