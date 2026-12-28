//! A parser for the parts of the DBC format that affect bytes on the bus:
//! `BO_` (messages), `SG_` (signals), `VAL_` (named values) and
//! `SIG_VALTYPE_` (IEEE floats). Everything else is ignored.
//!
//! Problems are collected instead of stopping at the first one, so one run
//! reports everything that is wrong with a file.

use std::fmt;

/// Set in a DBC message ID when the frame uses a 29-bit identifier.
const EXTENDED_FLAG: u32 = 0x8000_0000;
/// Vector tools park unassigned signals in this pseudo-message.
const ORPHAN_MESSAGE: &str = "VECTOR__INDEPENDENT_SIG_MSG";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ByteOrder {
    /// `@1`: the start bit is the least significant bit.
    Little,
    /// `@0`: the start bit is the most significant bit.
    Big,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Unsigned,
    Signed,
    Float32,
    Float64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Mux {
    /// Present in every frame.
    Always,
    /// Selects which multiplexed signals are present.
    Selector,
    /// Present only when the selector has this value.
    Case(u64),
}

#[derive(Debug, Clone, PartialEq)]
pub struct Signal {
    pub name: String,
    pub start: u16,
    pub width: u16,
    pub order: ByteOrder,
    pub kind: Kind,
    pub factor: f64,
    pub offset: f64,
    pub min: f64,
    pub max: f64,
    pub unit: String,
    pub mux: Mux,
    pub values: Vec<(i64, String)>,
    pub line: usize,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Message {
    pub id: u32,
    pub extended: bool,
    pub name: String,
    /// Payload length in bytes.
    pub len: u16,
    pub signals: Vec<Signal>,
    pub line: usize,
}

impl Message {
    pub fn selector(&self) -> Option<&Signal> {
        self.signals.iter().find(|s| s.mux == Mux::Selector)
    }
}

#[derive(Debug, Default, Clone, PartialEq)]
pub struct Database {
    pub messages: Vec<Message>,
    pub errors: Vec<ParseError>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ParseError {
    pub line: usize,
    /// Message the broken line belongs to, when there is one.
    pub message: Option<String>,
    pub reason: String,
    /// The statement can be ignored without changing any generated code.
    pub harmless: bool,
}

impl fmt::Display for ParseError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "line {}: {}", self.line, self.reason)
    }
}

/// A cursor over one statement. Every method skips leading whitespace.
struct Cursor<'a> {
    rest: &'a str,
}

impl<'a> Cursor<'a> {
    fn new(text: &'a str) -> Self {
        Self { rest: text }
    }

    fn eat(&mut self, token: char) -> Result<(), String> {
        self.rest = self.rest.trim_start();
        match self.rest.strip_prefix(token) {
            Some(rest) => {
                self.rest = rest;
                Ok(())
            }
            None => Err(format!("expected '{token}' before '{}'", self.preview())),
        }
    }

    fn take_while(&mut self, what: &str, keep: impl Fn(char) -> bool) -> Result<&'a str, String> {
        self.rest = self.rest.trim_start();
        let end = self.rest.find(|c| !keep(c)).unwrap_or(self.rest.len());
        if end == 0 {
            return Err(format!("expected {what} before '{}'", self.preview()));
        }
        let (token, rest) = self.rest.split_at(end);
        self.rest = rest;
        Ok(token)
    }

    fn word(&mut self) -> Result<&'a str, String> {
        self.take_while("a name", |c| c.is_alphanumeric() || c == '_')
    }

    fn number<T: std::str::FromStr>(&mut self) -> Result<T, String> {
        let token = self.take_while("a number", |c| {
            c.is_ascii_digit() || matches!(c, '+' | '-' | '.' | 'e' | 'E')
        })?;
        token
            .parse()
            .map_err(|_| format!("'{token}' is not a valid number here"))
    }

    fn string(&mut self) -> Result<&'a str, String> {
        self.eat('"')?;
        let end = self.rest.find('"').ok_or("unterminated string")?;
        let text = &self.rest[..end];
        self.rest = &self.rest[end + 1..];
        Ok(text)
    }

    fn preview(&self) -> String {
        self.rest.chars().take(16).collect()
    }
}

pub fn parse(text: &str) -> Database {
    let mut db = Database::default();
    // Signals follow their message; `None` means the message line was unusable.
    let mut current: Option<Message> = None;
    let mut in_message = false;
    let mut late: Vec<(usize, String)> = Vec::new();

    let mut lines = text.lines().enumerate();
    while let Some((index, raw)) = lines.next() {
        let line = index + 1;
        let trimmed = raw.trim();
        if let Some(body) = trimmed.strip_prefix("BO_ ") {
            db.messages.extend(current.take());
            in_message = true;
            match parse_message(body, line) {
                Ok(message) => current = Some(message),
                Err(reason) => db.errors.push(ParseError {
                    line,
                    message: None,
                    reason,
                    harmless: false,
                }),
            }
        } else if let Some(body) = trimmed.strip_prefix("SG_ ") {
            match (parse_signal(body, line), current.as_mut()) {
                (Ok(signal), Some(message)) => message.signals.push(signal),
                (Err(reason), message) => db.errors.push(ParseError {
                    line,
                    message: message.map(|m| m.name.clone()),
                    reason,
                    harmless: false,
                }),
                (Ok(_), None) if !in_message => db.errors.push(ParseError {
                    line,
                    message: None,
                    reason: "signal outside of a message".into(),
                    harmless: false,
                }),
                (Ok(_), None) => {} // its message line was already reported
            }
        } else if trimmed.starts_with("CM_ ") {
            // Comments may span lines and may contain anything, even "BO_ ".
            let mut quotes = trimmed.matches('"').count();
            while quotes % 2 == 1 {
                match lines.next() {
                    Some((_, more)) => quotes += more.matches('"').count(),
                    None => break,
                }
            }
        } else if trimmed.starts_with("VAL_ ") || trimmed.starts_with("SIG_VALTYPE_ ") {
            // Applied at the end, because they refer to messages by ID.
            late.push((line, trimmed.to_string()));
        }
    }
    db.messages.extend(current.take());
    db.messages.retain(|m| m.name != ORPHAN_MESSAGE);

    for (line, statement) in late {
        let is_values = statement.starts_with("VAL_ ");
        let result = match statement.strip_prefix("VAL_ ") {
            Some(body) => apply_values(&mut db, body),
            None => apply_float(&mut db, statement.trim_start_matches("SIG_VALTYPE_ ")),
        };
        if let Err(reason) = result {
            db.errors.push(ParseError {
                line,
                message: None,
                reason,
                harmless: is_values,
            });
        }
    }
    db
}

fn split_id(raw: u32) -> (u32, bool) {
    (raw & !EXTENDED_FLAG, raw & EXTENDED_FLAG != 0)
}

/// `<id> <name>: <length> <sender>`
fn parse_message(body: &str, line: usize) -> Result<Message, String> {
    let mut c = Cursor::new(body);
    let (id, extended) = split_id(c.number()?);
    let name = c.word()?.to_string();
    c.eat(':')?;
    let len = c.number()?;
    Ok(Message {
        id,
        extended,
        name,
        len,
        signals: Vec::new(),
        line,
    })
}

/// `<name> [M|m<n>] : <start>|<width>@<order><sign> (<factor>,<offset>) [<min>|<max>] "<unit>" ...`
fn parse_signal(body: &str, line: usize) -> Result<Signal, String> {
    let mut c = Cursor::new(body);
    let name = c.word()?.to_string();
    let mux = match c.word() {
        Err(_) => Mux::Always,
        Ok("M") => Mux::Selector,
        Ok(token) => match token.strip_prefix('m').map(str::parse) {
            Some(Ok(case)) => Mux::Case(case),
            _ => return Err(format!("unsupported multiplexer '{token}' on {name}")),
        },
    };
    c.eat(':')?;
    let start = c.number()?;
    c.eat('|')?;
    let width = c.number()?;
    c.eat('@')?;
    let order = match c.take_while("a byte order", |ch| ch.is_ascii_digit())? {
        "0" => ByteOrder::Big,
        "1" => ByteOrder::Little,
        other => return Err(format!("unknown byte order '{other}' on {name}")),
    };
    let kind = if c.eat('+').is_ok() {
        Kind::Unsigned
    } else {
        c.eat('-')?;
        Kind::Signed
    };
    c.eat('(')?;
    let factor = c.number()?;
    c.eat(',')?;
    let offset = c.number()?;
    c.eat(')')?;
    c.eat('[')?;
    let min = c.number()?;
    c.eat('|')?;
    let max = c.number()?;
    c.eat(']')?;
    let unit = c.string()?.to_string();
    Ok(Signal {
        name,
        start,
        width,
        order,
        kind,
        factor,
        offset,
        min,
        max,
        unit,
        mux,
        values: Vec::new(),
        line,
    })
}

fn find_signal<'a>(
    db: &'a mut Database,
    raw_id: u32,
    name: &str,
) -> Result<&'a mut Signal, String> {
    let (id, extended) = split_id(raw_id);
    db.messages
        .iter_mut()
        .filter(|m| m.id == id && m.extended == extended)
        .flat_map(|m| m.signals.iter_mut())
        .find(|s| s.name == name)
        .ok_or_else(|| format!("no signal {name} in message {id:#x}"))
}

/// `<id> <signal> <n> "<text>" <n> "<text>" ... ;`
fn apply_values(db: &mut Database, body: &str) -> Result<(), String> {
    let mut c = Cursor::new(body);
    // `VAL_ <environment variable> ...` has no ID and does not affect frames.
    let Ok(id) = c.number() else { return Ok(()) };
    let name = c.word()?;
    let mut values = Vec::new();
    while !c.rest.trim_start().starts_with(';') && !c.rest.trim().is_empty() {
        let value = c.number::<f64>()? as i64;
        values.push((value, c.string()?.to_string()));
    }
    find_signal(db, id, name)?.values = values;
    Ok(())
}

/// `<id> <signal> : <1 = float, 2 = double>;`
fn apply_float(db: &mut Database, body: &str) -> Result<(), String> {
    let mut c = Cursor::new(body);
    let id = c.number()?;
    let name = c.word()?;
    let _ = c.eat(':'); // some tools leave the colon out
    let kind = match c.number::<u8>()? {
        0 => return Ok(()),
        1 => Kind::Float32,
        2 => Kind::Float64,
        other => return Err(format!("unknown value type {other} on {name}")),
    };
    find_signal(db, id, name)?.kind = kind;
    Ok(())
}
