"""UAE asking prices through the documented UAEProperty API on RapidAPI."""

import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

HOST = "uae-real-estate-api.p.rapidapi.com"
MAX_BODY = 2_000_000
DEFAULT_COOLDOWN = 900


class FeedError(Exception):
    pass


class ListingUnavailable(FeedError):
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


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def positive_price(value):
    if type(value) is int and 0 < value <= 1_000_000_000_000:
        return value
    raise FeedError("The source returned an invalid asking price.")


def integer(value, name):
    if type(value) is not int or value < 0:
        raise FeedError(f"The source returned invalid {name}.")
    return value


def retry_delay(header, now):
    if not header:
        return DEFAULT_COOLDOWN
    if re.fullmatch(r"[0-9]{1,10}", header.strip()):
        return max(1, int(header))
    try:
        deadline = parsedate_to_datetime(header)
        if deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=timezone.utc)
        return max(1, (deadline - now).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return DEFAULT_COOLDOWN


def bayut_listing(item):
    if not isinstance(item, dict):
        raise FeedError("The source returned a malformed listing.")
    identity = item.get("externalID")
    if type(identity) in (int, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", str(identity)):
        title = item.get("title")
        if not isinstance(title, str) or not title.strip():
            title = f"Bayut listing {identity}"
        return Listing(str(identity), " ".join(title.split())[:180], positive_price(item.get("price")))
    raise FeedError("A listing is missing its stable Bayut ID.")


class Bayut:
    def __init__(self, key, max_pages=10):
        if not key or not re.fullmatch(r"[A-Za-z0-9_-]+", key):
            raise FeedError("Set SOVRA_HOUSING_API_KEY to your RapidAPI key.")
        self.key = key
        self.max_pages = max_pages
        self.opener = build_opener(NoRedirect())
        self.cooldown_until = 0
        self.cooldown_reason = ""

    def page(self, area, purpose, number):
        parameters = {
            "platform": "other",
            "location": area,
            "purpose": purpose,
            "sort": "newest",
            "property_type": "apartment,villa,townhouse,penthouse",
            "page": number,
        }
        if purpose == "rent":
            parameters["rent_frequency"] = "yearly"
        return self.request("search-properties", parameters)

    def details(self, external_id, purpose):
        response = self.request("property-details", {"platform": "other", "property_id": external_id})
        item = response.get("data") if isinstance(response, dict) else None
        if not isinstance(item, dict) or response.get("success") is not True or response.get("platform") != "other":
            raise FeedError("The source did not return valid listing details.")
        scope = item.get("purpose")
        expected = {"for-sale", "sale", "buy"} if purpose == "buy" else {"for-rent", "rent"}
        if not isinstance(scope, str) or scope.strip().lower() not in expected:
            raise ListingUnavailable("The listing is outside the original sale or rental scope.")
        if purpose == "rent" and str(item.get("rentFrequency")).lower() not in ("yearly", "annual"):
            raise ListingUnavailable("The listing no longer gives an annual asking rent.")
        listing = bayut_listing(item)
        if listing.external_id != external_id:
            raise FeedError("The source returned details for a different listing.")
        return listing

    def request(self, endpoint, parameters):
        if time.monotonic() < self.cooldown_until:
            raise FeedError(self.cooldown_reason)
        request = Request(f"https://{HOST}/{endpoint}?{urlencode(parameters)}", headers={
            "x-rapidapi-key": self.key,
            "x-rapidapi-host": HOST,
            "Accept": "application/json",
        })
        for attempt in range(3):
            try:
                with self.opener.open(request, timeout=15) as response:
                    body = response.read(MAX_BODY + 1)
                if len(body) > MAX_BODY:
                    raise FeedError("The source response exceeded the scan limit.")
                return json.loads(body)
            except HTTPError as error:
                status = error.code
                retry_after = error.headers.get("Retry-After") if error.headers is not None else None
                error.close()
                if status in (404, 410) and endpoint == "property-details":
                    raise ListingUnavailable("The source no longer returned this listing.") from None
                if status in (401, 403):
                    self.cooldown_until = time.monotonic() + DEFAULT_COOLDOWN
                    self.cooldown_reason = "The listing source refused the key or subscription."
                    raise FeedError(self.cooldown_reason) from None
                if status == 429:
                    delay = retry_delay(retry_after, datetime.now(timezone.utc))
                    self.cooldown_until = time.monotonic() + delay
                    self.cooldown_reason = "The listing source rate limit was reached. The scanner will retry later."
                    raise FeedError(self.cooldown_reason) from None
                if status < 500 or attempt == 2:
                    raise FeedError(f"The listing source returned HTTP {status}.") from None
            except (URLError, TimeoutError, OSError):
                if attempt == 2:
                    raise FeedError("The listing source could not be reached.") from None
            except (ValueError, UnicodeError):
                raise FeedError("The listing source returned unreadable JSON.") from None
            time.sleep(2 ** attempt)

    def scan(self, area, purpose):
        listings = {}
        totals = set()
        page_counts = set()
        for number in range(1, self.max_pages + 1):
            response = self.page(area, purpose, number)
            data = response.get("data") if isinstance(response, dict) else None
            if not isinstance(data, dict) or response.get("success") is not True or response.get("platform") != "other":
                raise FeedError("The listing source did not return a successful Bayut search.")
            total = integer(data.get("total"), "result count")
            pages = integer(data.get("totalPages"), "page count")
            items = data.get("properties")
            if (data.get("page") != number or not isinstance(items, list)
                    or bool(items) != bool(total) or (total and pages < number)):
                raise FeedError("The listing source returned an inconsistent result page.")
            totals.add(total)
            page_counts.add(pages)
            for item in items:
                listing = bayut_listing(item)
                if purpose == "rent" and str(item.get("rentFrequency")).lower() not in ("yearly", "annual"):
                    raise FeedError("The source returned a listing without an annual asking rent.")
                old = listings.setdefault(listing.external_id, listing)
                if old.price != listing.price:
                    raise FeedError("A listing changed price during the scan. Try again.")
            if number >= pages:
                break
        complete = (len(totals) == len(page_counts) == 1 and number >= pages and len(listings) == total)
        return Scan("bayut", tuple(listings.values()), max(totals), complete)
