# Housing tracker for Sovra

Follow asking prices in an area, such as Abu Dhabi. The daily scanner keeps one
record per Bayut listing ID and records price changes observed between scans. Open the
sandbox dashboard in Sovra to see trends, scan coverage and individual price
history. You can also use the saved-homes notebook independently.

## Start tracking

1. In Sovra, open **Plugins → Add from GitHub** and enter
   `https://github.com/shaunbarney/sovra-housing-tracker`. Review the package,
   turn it on, and choose **Open workspace**. You can reopen it from **Skills**.
   To try a local checkout, choose **Add from folder** and select this checkout.
2. In **Track an area**, enter **Abu Dhabi**, choose **For sale** or **Annual
   rent**, and click **Track daily**. You can also type `Track Abu Dhabi daily`
   or `Track Abu Dhabi for rent daily` in the page's housing chat.
3. Connect the daily scanner once on the computer that runs Sovra. Use
   **Asking prices** to see each area's last scan and **Pause tracking** to stop
   future scans for that area. Past scans and observed prices stay available.

## Connect the daily scanner

The companion needs Python 3.11 or newer and a key for the
[UAEPropertyAPI listing service on RapidAPI](https://uaepropertyapi.com/documentation/uae-real-estate-api#search-properties).
It uses the Bayut source with the provider's area lookup. Verify the plan's
request quota before increasing coverage. The collector uses up to 10 search
pages and 6 earlier listing checks per watch on a successful daily scan by
default. Retries can use additional requests. If the provider limits requests,
the scanner waits for its retry window before requesting any other area or
listing.

Run the following inside a permanent local checkout. On Linux with systemd
user credential encryption, this asks for your key in the terminal, starts the
scanner and enables it at sign-in.

```sh
python3 -m tracker install-service
```

It stores the key as an encrypted systemd credential, under `~/.sovra-housing`
by default. Check progress with
`journalctl --user -u sovra-housing.service -n 30`. When replacing an expired
key, run `python3 -m tracker install-service --replace-key` with the same scanner
settings to save the new key and restart. Your listing history stays in place.
Stop the scanner and turn off
automatic startup with `systemctl --user disable --now sovra-housing.service`.
The computer and user service need to be running for scans to happen. Turning off the plugin in Sovra stops future scans from a connected companion. After a
period offline, it scans the current Abu Dhabi calendar day when it next runs.

For a foreground run on Linux, macOS or Windows, set
`SOVRA_HOUSING_API_KEY` in that terminal's environment and run
`python3 -m tracker --with-sovra run`. The scanner stays on until you stop the
process. Use `scan` instead of `run` to check everything due once. You can set
`--max-pages` and `--recheck-limit` on these commands or when installing the
service. Every request goes to the listing provider and sends the relevant
area and filters, or the ID of an earlier listing being checked.

Automatic dashboard refresh needs a Sovra build with the companion snapshot
bridge. In earlier builds, choose **Connect the daily scanner → Or open a saved
housing snapshot** and pick `~/.sovra-housing/housing-snapshot.json`. For a
local-folder install, pass
`--plugin-id io.github.local.<folder-name>` before `install-service`, `run`
or `scan`. Use the folder's lowercase plugin name. Pass
`--sovra-data /path/to/app-data` before the command when using a custom data
directory.

## Read the dashboard

- The line shows the median asking price in AED for each day with prices.
  Sale and annual rent have separate watches. Different homes can appear
  on different days. Use **Scan history and coverage** for the exact values.
- A hollow point marks a capped or incomplete scan. During sampled scans the
  collector also revisits previously seen listings by ID, within the configured
  request budget. Those checks update individual histories outside the daily
  search median.
- **Recent listings** shows unique listings and their last observed prices.
  Expand **Price history** to see observed changes. Distinct ads with different
  IDs are kept separately because they can refer to different units. A listing
  can drop out of the results and still remain in your history.
- Each area counts changes relative to its own last observed price. Overlapping
  areas can both show the change and share one listing and price history.
- The local SQLite database keeps the scan and price history. The dashboard
  shares its preview space across areas, scan trends and individual price
  changes. Failed scans are labelled and preserve the prior
  price observations. The dashboard flags missing scans after 1 a.m. Abu Dhabi
  time, and flags stale scanner updates separately. Empty results have no
  median.
- The notebook still supports `save property Oak Cottage in Riverside at 420000`,
  `save area Riverside value 450000`, `find in Riverside under 500000`, and
  `recommend`.

You can manage watches without Sovra using
`python3 -m tracker track Abu Dhabi --purpose rent` or
`python3 -m tracker pause Abu Dhabi --purpose rent`. Watches created in Sovra
are managed from the workspace when running with `--with-sovra`.

## Local checks

```sh
python3 tools/update-workspace.py --check
python3 -m unittest discover -s tests -p 'test_*.py'
node --test
```

Run the browser journey with Python Playwright, Chrome and a Sovra checkout
that includes the bridge:

```sh
SOVRA_HARNESS=/path/to/SovraHarness python3 tests/page.py \
  --log-dir /tmp/housing-check --screenshot /tmp/housing-check/dashboard.png
```

Use Sovra's repository checker to validate the complete package. From a
SovraHarness checkout:

```sh
cargo run -p sovra-skills --example check_repository -- \
  /path/to/sovra-housing-tracker shaunbarney/sovra-housing-tracker
```

Run `python3 tools/update-workspace.py` after changing workspace files to
refresh their checksums. The source is available under the [MIT License](LICENSE).
