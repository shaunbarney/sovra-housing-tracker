# Housing tracker

See what homes cost in an area of the UAE, such as Abu Dhabi, and watch how asking
prices move. Works inside Sovra with nothing else to install.

## Use it in Sovra

1. In Sovra, open **Plugins → Your plugins → Add a plugin** and add
   `shaunbarney/sovra-housing-tracker`.
2. Review what it asks for, choose **Allow and turn on**, then **Open workspace**.
3. Type an area, or press **Abu Dhabi**, and choose **Check prices**.

The workspace shows the typical asking price, the listings returned by the
source, and a **Save** button beside each one. It checks active watches once
per day on opening. **Tracked areas** shows each watch's most recent price and
check status. Select a card to see that area's chart and listing history.
You can follow up to 12 area and listing-type combinations.

In chat you can also ask *"What do homes cost on Al Reem Island?"*.

### Schedule a daily check

Background checks require a Sovra build with **Run a plugin tool** and support
for saved tool results. The **Track daily** and **Schedule daily** buttons
also require support for schedule setup from a workspace. This integration
has been tested in a Sovra development build.

Enter an area, choose **Buy** or **Rent**, and select **Track daily**. Review
the time in **Schedules** and choose **Save schedule**. Use **Schedule daily**
beside an existing watch to set up its task. You can also type
**Track Abu Dhabi daily** in the Area box and press Enter.

Keep Sovra running at the scheduled time. The workspace can be closed, and
the next time you open it the result appears in the chart and listing history.
To stop background checks, pause the task in **Schedules**.

For manual setup, on Sovra builds with **Run a plugin tool**, use this prompt in a daily schedule
to check Saadiyat Island with the workspace closed:

```text
/run-plugin --save-result io.github.shaunbarney.sovra-housing-tracker check_prices {"area":"Saadiyat Island","purpose":"buy"}
```

Add **Saadiyat Island** to the workspace and choose **For sale** before setting
the schedule. For a local-folder installation, use its installed plugin ID. In
**Schedules**, choose a daily time and paste the command into **What should
Sovra do?**. Leave Sovra running at that time. The result also appears in the
schedule's chat. Reopen the workspace to see the saved scan in price history.
Pause or remove the corresponding task in **Schedules** to stop source requests.

### Where the prices come from

Prices come from [Listint](https://listint.com/en/connect-claude-to-listint), a UAE
property site with a free public service for assistants. It needs no account or key.
The plugin sends the area and whether you want to buy or rent, and nothing about you.
Listint does not list every home in the UAE, so treat the typical price as a guide.
When Listint has no homes in an area the page says so; it never shows homes from
somewhere else. One check reads up to 96 homes and marks larger areas as partial.

Your areas, history and saved homes stay on your computer. Sovra runs the price
checker (`prices/`, built to `plugin.wasm`) in its sandbox, where it can contact
`api.aqaryai.com` and nothing else.

## Advanced: bring your own listing feed

Everything below is optional. It is for people who have their own feed and want a
scanner that runs while Sovra is closed.

## Run the scanner

From a checkout of this repository, start the local browser dashboard.

```
python3 -m tracker serve
```

Open http://127.0.0.1:8765, enter **Abu Dhabi**, choose **For sale** or
**Annual rent**, and click **Track daily**. You can also type
**Track Abu Dhabi daily** under **Add a home yourself**.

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
- **Homes** shows unique listings and their last observed prices.
  Expand **Price history** to see changes. Overlapping areas share one listing
  and one price history.
- Missing or failed scans leave previous observations available. Pause a watch
  from the dashboard to stop future scans.
- Data lives under **~/.sovra-housing** by default. The database keeps the full
  history and the dashboard shows a preview.
- Under **Your saved homes**, choose **Add a home yourself** to save a home or a note
  on an area, find matches and ask for a suggestion. For example, type
  **save property Oak Cottage in Riverside at 420000**.

## Optional Sovra workspace

The standalone route above uses free software. SovraHarness is separately
licensed under its source-available license.

In Sovra, use **Plugins → Add from folder** and select this checkout. Review the
package, turn it on and choose **Open workspace**. To sync the watch settings,
pass **--with-sovra** before the scanner command. For a local-folder install,
pass **--plugin-id io.github.local.<folder-name>** before the scanner command as
well, using the plugin's ID. Automatic refresh uses the companion snapshot
bridge. **Advanced: use your own price list** also opens a saved snapshot.
[License for SovraHarness](https://github.com/Sovra-AI/SovraHarness/blob/main/LICENSE)

## Local checks

```sh
python3 tools/build-prices.py   # only after changing prices/
cargo test --manifest-path prices/Cargo.toml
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
