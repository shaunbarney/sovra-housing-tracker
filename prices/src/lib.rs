//! Looks up today's asking prices for an area on Listint, a public UAE listings
//! site. Sovra runs this in its sealed box: it can reach `api.aqaryai.com` over
//! HTTPS and nothing else. It sends the area and "sale or rent", never anything
//! about the person.
//!
//! Endpoint and limits: <https://listint.com/en/connect-claude-to-listint>.

use serde_json::{Value, json};

const ENDPOINT: &str = "https://api.aqaryai.com/mcp";
/// The largest page the service gives, and the most requests Sovra allows a call.
const PAGE: usize = 12;
const PAGES: usize = 8;
const MAX_TITLE: usize = 100;

/// Sends one request body and returns the status and answer.
type Send<'a> = dyn FnMut(&Value) -> Result<(u64, String), String> + 'a;

pub fn answer(name: &str, arguments: &Value, send: &mut Send<'_>) -> Result<String, String> {
    if name != "check_prices" {
        return Err("This plugin has no tool by that name.".into());
    }
    let area = arguments
        .get("area")
        .and_then(Value::as_str)
        .map(|area| area.split_whitespace().collect::<Vec<_>>().join(" "))
        .filter(|area| !area.is_empty() && area.chars().count() <= 120)
        .ok_or("Enter an area, such as Abu Dhabi.")?;
    let category = match arguments.get("purpose").and_then(Value::as_str) {
        Some("buy") | None => "Sale",
        Some("rent") => "Rent",
        Some(_) => return Err("Choose \"buy\" or \"rent\".".into()),
    };

    let mut homes: Vec<Value> = Vec::new();
    let mut complete = false;
    let mut outside_area = false;
    for page in 1..=PAGES {
        let found = search(&area, category, page, send)?;
        // With nothing left for this area, the service widens the search and
        // answers with homes from elsewhere. Those are not this area's prices.
        let elsewhere = found
            .get("relaxed_filters")
            .and_then(Value::as_array)
            .is_some_and(|relaxed| !relaxed.is_empty());
        let listings = found
            .get("listings")
            .and_then(Value::as_array)
            .ok_or("Listint's answer could not be read. Try again later.")?;
        if elsewhere || listings.is_empty() {
            complete = true;
            break;
        }
        for listing in listings {
            if !listing
                .get("location")
                .and_then(Value::as_str)
                .is_some_and(|location| {
                    location
                        .split(',')
                        .any(|part| area_key(part) == area_key(&area))
                })
            {
                outside_area = true;
                continue;
            }
            if let Some(home) = home(listing, category)
                && !homes.iter().any(|seen| seen["id"] == home["id"])
            {
                homes.push(home);
            }
        }
        if listings.len() < PAGE {
            complete = true;
            break;
        }
    }
    Ok(
        json!({ "source": "Listint", "complete": complete && !outside_area, "listings": homes })
            .to_string(),
    )
}

fn area_key(area: &str) -> String {
    let clean = area
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
        .to_lowercase();
    clean.strip_prefix("al ").unwrap_or(&clean).to_owned()
}

fn search(area: &str, category: &str, page: usize, send: &mut Send<'_>) -> Result<Value, String> {
    let request = json!({
        "jsonrpc": "2.0", "id": page, "method": "tools/call",
        "params": { "name": "search_listings", "arguments": {
            "collection": "unit", "category": category, "locations": [area],
            "page": page, "limit": PAGE,
        }},
    });
    let (status, body) = send(&request)?;
    match status {
        200 => {}
        429 => return Err("Listint is busy right now. Try again in a minute.".into()),
        _ => return Err("Listint could not answer right now. Try again later.".into()),
    }
    let unreadable = || "Listint's answer could not be read. Try again later.".to_string();
    let mut reply: Value = serde_json::from_str(event_data(&body)).map_err(|_| unreadable())?;
    if reply["result"]["isError"] == json!(true) {
        return Err("Listint could not search that area. Check the spelling and try again.".into());
    }
    match reply["result"]["structuredContent"].take() {
        found @ Value::Object(_) => Ok(found),
        _ => Err(unreadable()),
    }
}

/// The protocol lets a server answer as plain JSON or as a one-message event stream.
fn event_data(body: &str) -> &str {
    if body.trim_start().starts_with('{') {
        return body;
    }
    body.lines()
        .filter_map(|line| line.strip_prefix("data:"))
        .next_back()
        .unwrap_or(body)
}

fn home(listing: &Value, category: &str) -> Option<Value> {
    let text = |field: &str, limit: usize| -> String {
        let text = listing.get(field).and_then(Value::as_str).unwrap_or("");
        let text = text.split_whitespace().collect::<Vec<_>>().join(" ");
        text.chars().take(limit).collect()
    };
    let id = match listing.get("id")? {
        Value::String(id) => id.clone(),
        Value::Number(id) => id.to_string(),
        _ => return None,
    };
    let simple = !id.is_empty()
        && id.len() <= 40
        && id
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_');
    let price = listing.get("price").and_then(|price| {
        price.as_u64().or_else(|| {
            let price = price.as_f64()?;
            (price.is_finite() && price >= 1. && price < 1e12).then_some(price.round() as u64)
        })
    })?;
    if !simple
        || !(1..1_000_000_000_000).contains(&price)
        || listing["currency"] != json!("AED")
        || listing["category"] != json!(category)
    {
        return None;
    }
    let place = text("location", 160);
    let place = place
        .trim_end_matches(", UAE")
        .chars()
        .take(80)
        .collect::<String>();
    Some(json!({
        "id": id,
        "title": text("title", MAX_TITLE),
        "price": price,
        "beds": listing.get("bedrooms").and_then(Value::as_u64),
        "sqft": listing.get("area").and_then(Value::as_f64).map(|area| area.round() as u64)
            .filter(|_| listing["area_unit"] == json!("sqft")),
        "kind": text("property_type", 30),
        "place": place,
    }))
}

#[cfg(target_arch = "wasm32")]
mod sandbox {
    use super::*;

    #[link(wasm_import_module = "sovra")]
    unsafe extern "C" {
        fn fetch(request: *const u8, length: usize) -> usize;
        fn take_reply(buffer: *mut u8);
    }

    fn send(request: &Value) -> Result<(u64, String), String> {
        let request = json!({
            "url": ENDPOINT, "method": "POST", "body": request.to_string(),
            "headers": {
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "MCP-Protocol-Version": "2025-06-18",
            },
        })
        .to_string();
        // SAFETY: Sovra reads `request`, reports the reply's length, then fills a
        // buffer of exactly that length.
        let reply = unsafe {
            let mut reply = vec![0_u8; fetch(request.as_ptr(), request.len())];
            take_reply(reply.as_mut_ptr());
            reply
        };
        let reply: Value =
            serde_json::from_slice(&reply).map_err(|_| "Listint's answer could not be read.")?;
        if reply.get("error").is_some() {
            return Err(
                "Listint could not be reached. Check the internet connection and try again.".into(),
            );
        }
        let body = reply["body"].as_str().unwrap_or("").to_owned();
        Ok((reply["status"].as_u64().unwrap_or(0), body))
    }

    #[unsafe(no_mangle)]
    pub extern "C" fn sovra_alloc(length: usize) -> *mut u8 {
        Vec::<u8>::with_capacity(length).leak().as_mut_ptr()
    }

    #[unsafe(no_mangle)]
    pub extern "C" fn sovra_call(
        name: *const u8,
        name_length: usize,
        arguments: *const u8,
        arguments_length: usize,
    ) -> u64 {
        // SAFETY: Sovra wrote these bytes into buffers `sovra_alloc` returned.
        let (name, arguments) = unsafe {
            (
                std::slice::from_raw_parts(name, name_length),
                std::slice::from_raw_parts(arguments, arguments_length),
            )
        };
        let result = std::str::from_utf8(name)
            .map_err(|_| "This plugin has no tool by that name.".to_string())
            .and_then(|name| {
                let arguments = serde_json::from_slice(arguments)
                    .map_err(|_| "The arguments were not JSON.".to_string())?;
                answer(name, &arguments, &mut send)
            });
        let reply = match result {
            Ok(text) => json!({ "text": text }),
            Err(error) => json!({ "error": error }),
        };
        let bytes = reply.to_string().into_bytes().leak();
        ((bytes.as_ptr() as u64) << 32) | bytes.len() as u64
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn listing(id: usize, price: u64) -> Value {
        json!({ "id": id.to_string(), "title": " Two  bed ", "price": price, "currency": "AED",
            "category": "Sale", "bedrooms": 2, "area": 1200.4, "area_unit": "sqft",
            "property_type": "Apartment", "location": "Al Reem Island, Abu Dhabi, UAE",
            "agent_name": "Never passed on" })
    }

    fn reply(listings: Vec<Value>, relaxed: &[&str]) -> Result<(u64, String), String> {
        let found = json!({ "listings": listings, "relaxed_filters": relaxed });
        Ok((
            200,
            json!({ "result": { "structuredContent": found } }).to_string(),
        ))
    }

    fn check(arguments: Value, send: &mut Send<'_>) -> Result<Value, String> {
        answer("check_prices", &arguments, send).map(|text| serde_json::from_str(&text).unwrap())
    }

    #[test]
    fn reads_every_page_and_keeps_one_of_each_home() {
        let mut asked = Vec::new();
        let found = check(
            json!({ "area": " Abu  Dhabi ", "purpose": "buy" }),
            &mut |request| {
                let arguments = &request["params"]["arguments"];
                asked.push(arguments["page"].as_u64().unwrap());
                assert_eq!(arguments["locations"], json!(["Abu Dhabi"]));
                assert_eq!(arguments["category"], json!("Sale"));
                match asked.len() {
                    1 => reply((0..12).map(|id| listing(id, 1_000_000)).collect(), &[]),
                    _ => reply(vec![listing(11, 1_000_000), listing(12, 2_000_000)], &[]),
                }
            },
        )
        .unwrap();
        assert_eq!(asked, [1, 2]);
        assert_eq!(found["complete"], json!(true));
        assert_eq!(found["listings"].as_array().unwrap().len(), 13);
        let home = &found["listings"][0];
        assert_eq!(home["title"], json!("Two bed"));
        assert_eq!(home["place"], json!("Al Reem Island, Abu Dhabi"));
        assert_eq!(home["sqft"], json!(1200));
        assert!(!found.to_string().contains("Never passed on"));
    }

    #[test]
    fn homes_from_a_widened_search_are_never_counted() {
        let found = check(
            json!({ "area": "Saadiyat Island", "purpose": "buy" }),
            &mut |_| reply(vec![listing(1, 5)], &["location: Saadiyat Island"]),
        )
        .unwrap();
        assert_eq!(found["listings"], json!([]));
    }

    #[test]
    fn silently_widened_results_preserve_only_the_requested_district() {
        let mut matching = listing(2, 1_700_000);
        matching["location"] = json!("Al Saadiyat Island, Nouran Living, Abu Dhabi, UAE");
        let found = check(
            json!({"area": "Saadiyat Island", "purpose": "buy"}),
            &mut |_| reply(vec![listing(1, 900_000), matching.clone()], &[]),
        )
        .unwrap();
        assert_eq!(found["listings"].as_array().unwrap().len(), 1);
        assert_eq!(found["listings"][0]["id"], json!("2"));
        assert_eq!(found["complete"], json!(false));
    }

    #[test]
    fn stops_at_the_request_limit_and_says_the_list_is_partial() {
        let mut page = 0;
        let found = check(json!({ "area": "Abu Dhabi" }), &mut |_| {
            page += 1;
            reply((0..12).map(|id| listing(page * 100 + id, 9)).collect(), &[])
        })
        .unwrap();
        assert_eq!(page, PAGES);
        assert_eq!(found["complete"], json!(false));
        assert!(found.to_string().len() < 64 * 1024);
    }

    #[test]
    fn unusable_records_and_answers_are_refused() {
        let mut rent = listing(1, 100);
        rent["category"] = json!("Rent");
        let mut dollars = listing(2, 100);
        dollars["currency"] = json!("USD");
        let found = check(json!({ "area": "Abu Dhabi" }), &mut |_| {
            reply(
                vec![
                    rent.clone(),
                    dollars.clone(),
                    listing(3, 0),
                    listing(4, 100),
                ],
                &[],
            )
        })
        .unwrap();
        assert_eq!(found["listings"].as_array().unwrap().len(), 1);
        for (status, body) in [(429, ""), (500, ""), (200, "<html>"), (200, "{}")] {
            assert!(
                check(json!({ "area": "Abu Dhabi" }), &mut |_| Ok((
                    status,
                    body.into()
                )))
                .is_err()
            );
        }
        assert!(check(json!({ "area": " " }), &mut |_| unreachable!()).is_err());
        assert!(
            check(
                json!({ "area": "Dubai", "purpose": "x" }),
                &mut |_| unreachable!()
            )
            .is_err()
        );
    }
}
