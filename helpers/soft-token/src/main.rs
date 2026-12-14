use std::collections::HashSet;
use std::io::{self, Read};
use std::process::ExitCode;

use abna::{MutationsList, Session};
use serde::{Deserialize, Serialize};

const MAX_PAGES: u8 = 10;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    iban: String,
    card: u16,
    pin: String,
    pages: u8,
}

#[derive(Serialize)]
struct Entry {
    transaction_timestamp: String,
    amount: String,
    currency: String,
    counterparty: String,
    description_lines: Vec<String>,
}

#[derive(Default, Serialize)]
struct Outcome {
    pages_read: u8,
    has_more: bool,
    clear_cache_requested: bool,
    entries: Vec<Entry>,
}

impl Outcome {
    fn append_page(
        &mut self,
        response: MutationsList,
        seen: &mut HashSet<String>,
    ) -> Result<Option<String>, u8> {
        let next = response.last_mutation_key;
        if let Some(cursor) = &next {
            if cursor.is_empty() || seen.contains(cursor) {
                return Err(5);
            }
        }
        if response
            .mutations
            .iter()
            .any(|item| !item.mutation.amount.is_finite())
        {
            return Err(5);
        }
        if let Some(cursor) = &next {
            seen.insert(cursor.clone());
        }
        self.pages_read += 1;
        self.clear_cache_requested |= response.clear_cache_indicator;
        self.has_more = next.is_some();
        self.entries
            .extend(response.mutations.into_iter().map(|item| {
                let row = item.mutation;
                Entry {
                    transaction_timestamp: row.transaction_timestamp.to_string(),
                    amount: row.amount.to_string(),
                    currency: row.currency_iso_code,
                    counterparty: row.counter_account_name,
                    description_lines: row.description_lines,
                }
            }));
        Ok(next)
    }
}

fn read_request(mut reader: impl Read) -> Result<Request, u8> {
    let mut buffer = Vec::new();
    reader
        .by_ref()
        .take(1025)
        .read_to_end(&mut buffer)
        .map_err(|_| 2u8)?;
    if buffer.len() > 1024 {
        return Err(2);
    }
    let input: Request = serde_json::from_slice(&buffer).map_err(|_| 2u8)?;
    let iban = input.iban.as_bytes();
    if iban.len() != 18
        || !iban.starts_with(b"NL")
        || &iban[4..8] != b"ABNA"
        || !iban[2..4].iter().chain(&iban[8..]).all(u8::is_ascii_digit)
        || input.card == 0
        || input.pin.len() != 5
        || !input.pin.bytes().all(|byte| byte.is_ascii_digit())
        || !(1..=MAX_PAGES).contains(&input.pages)
    {
        return Err(2);
    }
    Ok(input)
}

async fn fetch(input: Request) -> Result<Outcome, u8> {
    let mut session = Session::new(input.iban.clone()).await.map_err(|_| 3u8)?;
    session
        .login(input.card, &input.pin)
        .await
        .map_err(|_| 4u8)?;
    let mut outcome = Outcome::default();
    let mut next = None;
    let mut seen = HashSet::new();
    for _ in 0..input.pages {
        let response = session
            .mutations(&input.iban, next.as_deref())
            .await
            .map_err(|_| 5u8)?;
        next = outcome.append_page(response, &mut seen)?;
        if next.is_none() {
            break;
        }
    }
    Ok(outcome)
}

#[tokio::main(flavor = "current_thread")]
async fn main() -> ExitCode {
    let result = match read_request(io::stdin().lock()) {
        Ok(input) => fetch(input).await,
        Err(code) => Err(code),
    };
    match result {
        Ok(outcome) => match serde_json::to_writer(io::stdout().lock(), &outcome) {
            Ok(()) => ExitCode::SUCCESS,
            Err(_) => ExitCode::from(6),
        },
        Err(code) => ExitCode::from(code),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use abna::MutationsResponse;
    use serde_json::Value;

    fn fixture() -> Value {
        serde_json::from_str(include_str!("../../../tests/fixtures/mutation_pages.json")).unwrap()
    }

    #[test]
    fn validates_request_and_preserves_a_leading_zero_in_the_pin() {
        let raw = br#"{"iban":"NL00ABNA0000000001","card":123,"pin":"01234","pages":1}"#;
        assert_eq!(read_request(raw.as_slice()).unwrap().pin, "01234");
        let invalid = br#"{"iban":"NL00ABNA0000000001","card":123,"pin":"1234","pages":1}"#;
        assert!(read_request(invalid.as_slice()).is_err());
    }

    #[test]
    fn parses_the_same_synthetic_pages_as_the_python_client() {
        let fixture = fixture();
        let mut outcome = Outcome::default();
        let mut seen = HashSet::new();
        for (index, page) in fixture["pages"].as_array().unwrap().iter().enumerate() {
            let response: MutationsResponse = serde_json::from_str(&page.to_string()).unwrap();
            let cursor = outcome
                .append_page(response.mutations_list, &mut seen)
                .unwrap();
            assert_eq!(cursor.as_deref(), fixture["cursors"][index].as_str());
        }
        assert_eq!(
            serde_json::to_value(outcome).unwrap(),
            fixture["normalized"]
        );
    }

    #[test]
    fn rejects_a_repeated_cursor_without_counting_its_page() {
        let fixture = fixture();
        let mut outcome = Outcome::default();
        let mut seen = HashSet::new();
        for expected in [Ok(Some("older-page".to_string())), Err(5)] {
            let page: MutationsResponse =
                serde_json::from_str(&fixture["pages"][0].to_string()).unwrap();
            assert_eq!(
                outcome.append_page(page.mutations_list, &mut seen),
                expected
            );
        }
        assert_eq!(outcome.pages_read, 1);
        assert_eq!(outcome.entries.len(), 1);
    }
}
