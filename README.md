# Track homes

Save homes you are considering, record what an area is worth, see which saved
homes match, and ask for one recommendation. The Homes page keeps that book on
this computer. You type the homes yourself. Nothing is read from a listing site.

This repository is open source under the [MIT License](LICENSE).

## Add it in Sovra

1. In Sovra, open **Plugins** in the menu on the left.
2. Paste this address into **Add from GitHub**:

   `https://github.com/shaunbarney/sovra-housing-tracker`

3. Choose **Add from GitHub**. The plugin is added switched off.
4. Choose **What's included**, then **Turn on**.
5. Choose **Open workspace**. The page has its own chat, under the saved homes.

The same page is also on **Skills** after the plugin is on. A later change to
this repository stays out until you choose **Check for update**, then **Update**.

## Use the chat on the page

| What you want | Type this |
| --- | --- |
| Save a home | `save property Oak Cottage in Riverside at 420000` |
| Record an area value | `save area Riverside value 450000` |
| See what matches | `find in Riverside under 500000` |
| Ask which one to look at | `recommend` |

Saving the same home again updates that home. The recommendation names one
saved home, or one saved area when no home fits, and uses the numbers already
saved. The next time you open the page, those homes and values are still there.

## Check this repository

From a [SovraHarness](https://github.com/Sovra-AI/SovraHarness) checkout:

```sh
python3 tools/update-workspace.py --check
node --test
cargo run -p sovra-skills --example check_repository -- \
  /path/to/sovra-housing-tracker shaunbarney/sovra-housing-tracker
```

`tools/update-workspace.py` rewrites the workspace checksums after you edit a
page file. Run it before you commit that edit.
