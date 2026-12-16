"""Read one keyless, timestamped listing feed for a daily scan cycle."""

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import cached_property
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree import ElementTree

UAE_TIME = timezone(timedelta(hours=4), "GST")
MAX_BODY = 8 * 1024 * 1024
MAX_XML_BODY = 16 * 1024 * 1024
PURPOSES = ("buy", "rent")


class FeedError(Exception):
    pass


@dataclass(frozen=True)
class Listing:
    external_id: str
    title: str
    price: int


@dataclass(frozen=True)
class Scan:
    source: str
    listings: tuple[Listing, ...]
    total: int
    complete: bool
    observed_at: datetime | None = None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def feed_location(location):
    parsed = urlsplit(location)
    if parsed.scheme.lower() in ("http", "https") or "://" in location:
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                or parsed.password is not None or parsed.fragment):
            raise ValueError("Enter a public HTTPS feed URL without credentials or a fragment.")
        return parsed.geturl()
    return str(Path(location).expanduser().resolve())


class ListingFeed:
    def __init__(self, location, now, xml_source=None):
        self.location = location
        self.now = now
        self.xml_source = xml_source

    def read(self, limit):
        if self.location.startswith("https://"):
            request = Request(self.location, headers={"Accept": "application/xml" if self.xml_source else "application/json"})
            with build_opener(NoRedirect()).open(request, timeout=20) as stream:
                return stream.read(limit + 1)
        path = Path(self.location)
        if not path.is_file():
            raise FeedError("Waiting for the listing feed file.")
        with path.open("rb") as stream:
            return stream.read(limit + 1)

    @cached_property
    def contents(self):
        try:
            limit = MAX_XML_BODY if self.xml_source else MAX_BODY
            raw = self.read(limit)
            if len(raw) > limit:
                return FeedError(f"The listing feed exceeds the {limit // (1024 * 1024)} MiB limit.")
            if self.xml_source:
                return parse_agency_xml(raw, self.now, self.xml_source)
            return parse_feed(json.loads(raw), self.now)
        except FeedError as error:
            return error
        except (URLError, OSError):
            return FeedError("The listing feed could not be opened.")
        except (ValueError, RecursionError):
            return FeedError("The listing feed contains unreadable JSON.")

    def scan(self, area, purpose):
        if isinstance(self.contents, FeedError):
            raise self.contents
        return self.contents.scan(area, purpose)


@dataclass
class FeedSnapshot:
    source: str
    observed_at: datetime
    coverage: dict
    listings: dict

    def scan(self, area, purpose):
        scope = (area.lower(), purpose)
        if scope not in self.coverage:
            raise FeedError("The listing feed does not cover this area and listing type.")
        listings = tuple(self.listings.get(scope, {}).values())
        complete = self.coverage[scope]
        return Scan(self.source, listings, len(listings), complete, self.observed_at)


def parse_feed(value, now):
    # Reuse the same area normalization that creates watches.
    from .store import area_name

    if not isinstance(value, dict) or value.get("format") != "sovra-listing-feed/v1":
        raise FeedError("Choose a sovra-listing-feed/v1 JSON feed.")
    source = value.get("source")
    if not isinstance(source, str) or not re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,63}", source):
        raise FeedError("The listing feed needs a stable source ID.")
    try:
        observed = datetime.fromisoformat(value.get("observed_at", ""))
        if observed.tzinfo is None or observed > now:
            raise ValueError
    except (TypeError, ValueError):
        raise FeedError("The listing feed needs a valid observation timestamp with a timezone.") from None
    if observed.astimezone(UAE_TIME).date() != now.astimezone(UAE_TIME).date():
        raise FeedError("Waiting for a new listing feed for today in Abu Dhabi.")

    coverage = {}
    listings = {}
    raw_coverage = value.get("coverage")
    raw_listings = value.get("listings")
    if not isinstance(raw_coverage, list) or not isinstance(raw_listings, list):
        raise FeedError("The listing feed needs coverage and listing arrays.")
    try:
        for item in raw_coverage:
            purpose = item["purpose"]
            scope = (area_name(item["area"]).lower(), purpose)
            if purpose not in PURPOSES or type(item["complete"]) is not bool or scope in coverage:
                raise ValueError
            coverage[scope] = item["complete"]
        seen = {}
        for item in raw_listings:
            identity, title, price, purpose = (
                item["id"], item["title"], item["price_aed"], item["purpose"],
            )
            if (not isinstance(identity, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", identity)
                    or not isinstance(title, str) or not title.strip()
                    or type(price) is not int or not 0 < price <= 1_000_000_000_000
                    or purpose not in PURPOSES):
                raise ValueError
            if purpose == "rent" and item.get("rent_period") != "year":
                raise ValueError
            areas = item["areas"]
            if not isinstance(areas, list) or not areas:
                raise ValueError
            scopes = {(area_name(area).lower(), purpose) for area in areas}
            if not scopes.issubset(coverage):
                raise ValueError
            listing = seen.setdefault(
                (purpose, identity), Listing(identity, " ".join(title.split())[:180], price),
            )
            if listing.price != price:
                raise ValueError
            for scope in scopes:
                listings.setdefault(scope, {})[identity] = listing
    except (KeyError, TypeError, ValueError):
        raise FeedError("The listing feed contains invalid coverage or listing records.") from None
    return FeedSnapshot(source, observed, coverage, listings)


def parse_agency_xml(raw, now, source):
    """Normalize the agency syndication format and then use the regular feed validator."""
    from .store import area_name

    try:
        document = raw.decode("utf-8-sig")
        if re.search(r"<!\s*(?:DOCTYPE|ENTITY)", document, re.IGNORECASE):
            raise ValueError
        root = ElementTree.fromstring(document)
        if root.tag != "list":
            raise ValueError
        timestamp = root.attrib["last_update"].strip()
        if re.fullmatch(r"\d{2}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", timestamp):
            timestamp = "20" + timestamp
        observed = datetime.strptime(timestamp, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UAE_TIME)
        if int(root.attrib["listing_count"]) != len(root):
            raise ValueError
    except (UnicodeError, ElementTree.ParseError, ValueError, KeyError):
        raise FeedError("The agency feed needs valid XML, a Gulf-time update date and a matching listing count.") from None

    coverage = {}
    listings = []
    for row in root:
        purpose = {"RS": "buy", "RR": "rent"}.get((row.findtext("offering_type") or "").strip())
        if not purpose or (row.findtext("sold_rented_offer") or "").strip().lower() in {"yes", "true", "1"}:
            continue
        price = row.findtext("price" if purpose == "buy" else "price/yearly")
        if not price or not re.fullmatch(r"[0-9]{1,13}", price.strip()) or int(price) == 0:
            continue
        areas = [text for tag in ("city", "community", "sub_community")
                 if (text := (row.findtext(tag) or "").strip())]
        if not areas:
            continue
        try:
            for area in areas:
                normalized = area_name(area)
                coverage[(normalized.lower(), purpose)] = {
                    "area": normalized, "purpose": purpose, "complete": False,
                }
        except ValueError:
            raise FeedError("The agency feed contains an invalid area name.") from None
        listings.append({
            "id": (row.findtext("reference_number") or "").strip(),
            "title": (row.findtext("title_en") or row.findtext("property_name") or "").strip(),
            "price_aed": int(price), "purpose": purpose, "areas": areas, "rent_period": "year",
        })
    return parse_feed({
        "format": "sovra-listing-feed/v1", "source": source, "observed_at": observed.isoformat(),
        "coverage": list(coverage.values()), "listings": listings,
    }, now)
