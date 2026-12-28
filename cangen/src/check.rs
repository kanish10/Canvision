//! Rejects definitions that would generate wrong or ambiguous code.
//!
//! Errors make a message unusable; warnings point at likely mistakes that
//! still have one clear meaning.

use std::collections::HashMap;
use std::fmt;

use crate::dbc::{Database, Kind, Message, Mux, Signal};
use crate::layout::bit_positions;

pub const MAX_PAYLOAD: u16 = 64; // CAN FD

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum Severity {
    Warning,
    Error,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Finding {
    pub severity: Severity,
    pub rule: &'static str,
    pub line: usize,
    /// Index into `Database::messages`, when the finding is about one message.
    pub message: Option<usize>,
    pub text: String,
}

impl fmt::Display for Finding {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let severity = match self.severity {
            Severity::Warning => "warning",
            Severity::Error => "error",
        };
        write!(f, "{}: {severity}[{}]: {}", self.line, self.rule, self.text)
    }
}

/// All findings, in file order.
pub fn check(db: &Database) -> Vec<Finding> {
    let mut findings: Vec<Finding> = db
        .errors
        .iter()
        .map(|e| Finding {
            severity: if e.harmless {
                Severity::Warning
            } else {
                Severity::Error
            },
            rule: if e.harmless { "ignored" } else { "syntax" },
            line: e.line,
            // A message with an unreadable signal must not be generated with
            // that signal silently missing.
            message: e
                .message
                .as_ref()
                .and_then(|name| db.messages.iter().position(|m| m.name == *name)),
            text: e.reason.clone(),
        })
        .collect();

    let mut ids: HashMap<(u32, bool), &str> = HashMap::new();
    let mut names: HashMap<String, &str> = HashMap::new();
    for (index, message) in db.messages.iter().enumerate() {
        let mut report = |severity, rule, line, text| {
            findings.push(Finding {
                severity,
                rule,
                line,
                message: Some(index),
                text,
            });
        };
        let name = &message.name;
        if let Some(first) = ids.insert((message.id, message.extended), name) {
            let text = format!("{name} reuses ID {:#x} of {first}", message.id);
            report(Severity::Error, "duplicate-id", message.line, text);
        }
        if let Some(first) = names.insert(name.to_lowercase(), name) {
            let text = format!("{name} has the same C name as {first}");
            report(Severity::Error, "duplicate-name", message.line, text);
        }
        if message.len > MAX_PAYLOAD {
            let text = format!("{name} is {} bytes; CAN FD allows 64", message.len);
            report(Severity::Error, "too-long", message.line, text);
        }
        check_signals(message, &mut report);
    }
    findings.sort_by_key(|f| f.line);
    findings
}

type Report<'a> = dyn FnMut(Severity, &'static str, usize, String) + 'a;

fn check_signals(message: &Message, report: &mut Report<'_>) {
    let mut names: HashMap<String, &str> = HashMap::new();
    let selectors: Vec<&Signal> = message
        .signals
        .iter()
        .filter(|s| s.mux == Mux::Selector)
        .collect();
    if selectors.len() > 1 {
        let text = format!("{} has {} selectors", message.name, selectors.len());
        report(Severity::Error, "mux", message.line, text);
    }
    // Which signals own each payload bit so far.
    let mut owners: Vec<Vec<&Signal>> = vec![Vec::new(); usize::from(message.len) * 8];

    for signal in &message.signals {
        let name = format!("{}.{}", message.name, signal.name);
        if let Some(first) = names.insert(signal.name.to_lowercase(), &signal.name) {
            let text = format!("{name} has the same C name as {first}");
            report(Severity::Error, "duplicate-name", signal.line, text);
        }
        if signal.factor == 0.0 {
            let text = format!("{name} has factor 0, so every value reads the same");
            report(Severity::Error, "zero-factor", signal.line, text);
        }
        let expected = match signal.kind {
            Kind::Float32 => Some(32),
            Kind::Float64 => Some(64),
            _ => None,
        };
        if signal.width == 0 || signal.width > 64 || expected.is_some_and(|w| w != signal.width) {
            let text = format!("{name} cannot be {} bits wide", signal.width);
            report(Severity::Error, "width", signal.line, text);
            continue;
        }
        check_mux(&name, signal, &selectors, report);

        let positions = bit_positions(signal);
        if positions.iter().any(|&p| usize::from(p) >= owners.len()) {
            let text = format!("{name} does not fit in {} bytes", message.len);
            report(Severity::Error, "out-of-frame", signal.line, text);
            continue;
        }
        let mut clashes: Vec<&str> = Vec::new();
        for position in positions {
            let bit = &mut owners[usize::from(position)];
            for other in bit.iter().filter(|o| can_coexist(signal, o)) {
                if !clashes.contains(&other.name.as_str()) {
                    clashes.push(&other.name);
                }
            }
            bit.push(signal);
        }
        if !clashes.is_empty() {
            let text = format!("{name} shares bits with {}", clashes.join(", "));
            report(Severity::Error, "overlap", signal.line, text);
        }
        check_range(&name, signal, report);
    }
}

fn check_mux(name: &str, signal: &Signal, selectors: &[&Signal], report: &mut Report<'_>) {
    match (signal.mux, selectors.first()) {
        (Mux::Selector, _) if signal.kind != Kind::Unsigned => {
            let text = format!("{name} is a selector and must be unsigned");
            report(Severity::Error, "mux", signal.line, text);
        }
        (Mux::Case(_), None) => {
            let text = format!("{name} is multiplexed but the message has no selector");
            report(Severity::Error, "mux", signal.line, text);
        }
        (Mux::Case(case), Some(selector)) if case > max_unsigned(selector.width) => {
            let text = format!("{name} needs {} = {case}, which cannot fit", selector.name);
            report(Severity::Error, "mux", signal.line, text);
        }
        _ => {}
    }
}

/// Two signals in different multiplexer cases may reuse the same bits.
fn can_coexist(a: &Signal, b: &Signal) -> bool {
    !matches!((a.mux, b.mux), (Mux::Case(x), Mux::Case(y)) if x != y)
}

/// `[0|0]` means "no range given".
fn check_range(name: &str, signal: &Signal, report: &mut Report<'_>) {
    if (signal.min == 0.0 && signal.max == 0.0)
        || matches!(signal.kind, Kind::Float32 | Kind::Float64)
    {
        return;
    }
    let (low, high) = physical_range(signal);
    // Allow one step of slack: ranges are often rounded by hand.
    let slack = signal.factor.abs();
    if signal.min < low - slack || signal.max > high + slack {
        let text = format!(
            "{name} declares [{}, {}] but {} bits can only hold [{low}, {high}]",
            signal.min, signal.max, signal.width
        );
        report(Severity::Warning, "range", signal.line, text);
    }
}

fn max_unsigned(width: u16) -> u64 {
    u64::MAX >> (64 - width.clamp(1, 64))
}

/// Smallest and largest raw values of an integer signal.
pub fn raw_range(signal: &Signal) -> (i128, i128) {
    let max = i128::from(max_unsigned(signal.width));
    match signal.kind {
        Kind::Signed => (-(max / 2) - 1, max / 2),
        _ => (0, max),
    }
}

fn physical_range(signal: &Signal) -> (f64, f64) {
    let (low, high) = raw_range(signal);
    let a = low as f64 * signal.factor + signal.offset;
    let b = high as f64 * signal.factor + signal.offset;
    (a.min(b), a.max(b))
}

/// Indexes of messages with at least one error.
pub fn unusable(findings: &[Finding]) -> Vec<usize> {
    let mut out: Vec<usize> = findings
        .iter()
        .filter(|f| f.severity == Severity::Error)
        .filter_map(|f| f.message)
        .collect();
    out.sort_unstable();
    out.dedup();
    out
}
