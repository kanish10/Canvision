//! Compares two versions of an interface.
//!
//! Teams that share a bus ship at different times, so what matters is whether
//! an old receiver still reads a new sender correctly.

use std::fmt;

use crate::dbc::{Database, Message, Signal};

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum Impact {
    /// Old and new software understand each other.
    Compatible,
    /// Same bytes on the bus, but generated names change, so code must be edited.
    Source,
    /// Old software would misread frames from new software.
    Wire,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Change {
    pub impact: Impact,
    pub text: String,
}

impl fmt::Display for Change {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let impact = match self.impact {
            Impact::Compatible => "ok      ",
            Impact::Source => "source  ",
            Impact::Wire => "BREAKING",
        };
        write!(f, "{impact} {}", self.text)
    }
}

pub fn diff(old: &Database, new: &Database) -> Vec<Change> {
    let mut changes = Vec::new();
    let mut push = |impact, text| changes.push(Change { impact, text });
    let same_id = |a: &Message, b: &Message| (a.id, a.extended) == (b.id, b.extended);

    for before in &old.messages {
        match new.messages.iter().find(|m| same_id(m, before)) {
            None => {
                let text = format!("{} ({:#x}) was removed", before.name, before.id);
                push(Impact::Wire, text);
            }
            Some(after) => diff_message(before, after, &mut push),
        }
    }
    for message in &new.messages {
        if !old.messages.iter().any(|m| same_id(m, message)) {
            let text = format!("{} ({:#x}) was added", message.name, message.id);
            push(Impact::Compatible, text);
        }
    }
    changes.sort_by_key(|c| std::cmp::Reverse(c.impact));
    changes
}

fn diff_message(old: &Message, new: &Message, push: &mut impl FnMut(Impact, String)) {
    if old.name != new.name {
        push(
            Impact::Source,
            format!("{} was renamed to {}", old.name, new.name),
        );
    }
    if old.len != new.len {
        // Receivers check the length, and a shorter frame loses signals.
        let text = format!("{} went from {} to {} bytes", new.name, old.len, new.len);
        push(Impact::Wire, text);
    }
    let removed = |s: &&Signal| !new.signals.iter().any(|n| n.name == s.name);
    let mut added: Vec<&Signal> = new
        .signals
        .iter()
        .filter(|n| !old.signals.iter().any(|s| s.name == n.name))
        .collect();

    for before in old.signals.iter().filter(removed) {
        let twin = added
            .iter()
            .position(|n| wire_change(before, n).is_none() && n.unit == before.unit);
        if let Some(index) = twin {
            let after = added.remove(index);
            let text = format!("{}.{} was renamed to {}", new.name, before.name, after.name);
            push(Impact::Source, text);
        } else {
            let text = format!("{}.{} was removed", new.name, before.name);
            push(Impact::Wire, text);
        }
    }
    for signal in added {
        let text = format!("{}.{} was added", new.name, signal.name);
        push(Impact::Compatible, text);
    }
    for before in &old.signals {
        let Some(after) = new.signals.iter().find(|n| n.name == before.name) else {
            continue;
        };
        let name = format!("{}.{}", new.name, after.name);
        if let Some(what) = wire_change(before, after) {
            push(Impact::Wire, format!("{name} changed {what}"));
        } else if before.unit != after.unit {
            let text = format!("{name} changed unit: '{}' to '{}'", before.unit, after.unit);
            push(Impact::Wire, text);
        } else if (before.min, before.max) != (after.min, after.max) {
            push(
                Impact::Compatible,
                format!("{name} changed its valid range"),
            );
        } else if before.values != after.values {
            push(Impact::Source, format!("{name} changed its named values"));
        }
    }
}

/// What makes the same bytes mean something else, if anything does.
fn wire_change(old: &Signal, new: &Signal) -> Option<String> {
    if (old.start, old.width, old.order) != (new.start, new.width, new.order) {
        return Some(format!(
            "position: {}|{} {:?} to {}|{} {:?}",
            old.start, old.width, old.order, new.start, new.width, new.order
        ));
    }
    if old.kind != new.kind {
        return Some(format!("type: {:?} to {:?}", old.kind, new.kind));
    }
    if (old.factor, old.offset) != (new.factor, new.offset) {
        return Some(format!(
            "scaling: x{} {:+} to x{} {:+}",
            old.factor, old.offset, new.factor, new.offset
        ));
    }
    if old.mux != new.mux {
        return Some(format!("multiplexing: {:?} to {:?}", old.mux, new.mux));
    }
    None
}
