# Changelog

## [Unreleased]

- Replace an expired key and restart the Linux scanner while keeping listing history.
- Count asking-price changes in every watched area that sees them while keeping one listing history.
- Preserve scan trends and recent listing price changes in large dashboard snapshots.
- Show missing daily scans separately from an inactive scanner.
- Wait for the listing provider's retry window across all watches after a rate limit.
- Pause the connected scanner when the housing plugin is switched off in Sovra.
- Follow sale or annual rent asking prices in an area with a daily companion scanner.
- Keep one record for each listing and record new price observations only when the asking price changes.
- Explore median prices, scan coverage, individual asking price history and previous saved homes in the Sovra sandbox.

## 1.0.0

- Homes page with its own chat to save a property, save an area value, list
  matching saved homes, and ask for one recommendation.
- Saved homes and area values stay on this computer and come back when the
  page opens again.
