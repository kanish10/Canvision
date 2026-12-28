use cangen::check::{check, unusable, Finding, Severity};
use cangen::dbc::{parse, ByteOrder, Kind, Mux};

const TRICKY: &str = include_str!("data/tricky.dbc");

fn message(signals: &str) -> String {
    format!("BO_ 1 Msg: 8 A\n{signals}")
}

fn rules(text: &str) -> Vec<&'static str> {
    check(&parse(text)).iter().map(|f| f.rule).collect()
}

fn errors(findings: &[Finding]) -> usize {
    let is_error = |f: &&Finding| f.severity == Severity::Error;
    findings.iter().filter(is_error).count()
}

#[test]
fn parses_every_part_of_a_signal() {
    let db = parse(TRICKY);
    assert_eq!(db.errors, []);
    let s = &db.messages[0].signals[0];
    assert_eq!((s.start, s.width, s.order), (3, 12, ByteOrder::Big));
    assert_eq!((s.kind, s.factor, s.offset), (Kind::Signed, 0.5, -10.0));
    assert_eq!((s.min, s.max, s.unit.as_str()), (-1034.0, 1013.5, "Nm"));
    assert_eq!(s.values[2], (-1, "Not available".to_string()));
    let muxed = &db.messages[2];
    assert_eq!(muxed.signals[0].mux, Mux::Selector);
    assert_eq!(muxed.signals[3].mux, Mux::Case(1));
}

#[test]
fn extended_ids_lose_the_flag_bit() {
    let db = parse(TRICKY);
    assert_eq!(
        (db.messages[1].id, db.messages[1].extended),
        (0x18ff_0001, true)
    );
    assert!(!db.messages[0].extended);
}

#[test]
fn comments_cannot_define_messages() {
    assert!(parse(TRICKY).messages.iter().all(|m| m.id != 99));
}

#[test]
fn value_types_turn_signals_into_floats() {
    let db = parse(TRICKY);
    let kinds: Vec<Kind> = db.messages[3].signals.iter().map(|s| s.kind).collect();
    assert_eq!(kinds, [Kind::Float32, Kind::Float64]);
}

#[test]
fn a_correct_file_has_no_findings() {
    assert_eq!(check(&parse(TRICKY)), []);
}

#[test]
fn one_run_reports_every_broken_line() {
    let db = parse("BO_ 1 A: 8 X\n SG_ a : 0|8@2+ (1,0) [0|1] \"\" X\n SG_ b 0|8\nBO_ x B: 8 X\n");
    let lines: Vec<usize> = db.errors.iter().map(|e| e.line).collect();
    assert_eq!(lines, [2, 3, 4]);
}

#[test]
fn a_message_with_an_unreadable_signal_is_unusable() {
    let db = parse(&message(" SG_ a : zero|8@1+ (1,0) [0|1] \"\" X\n"));
    assert_eq!(unusable(&check(&db)), [0]);
}

#[test]
fn finds_overlapping_signals() {
    let text = message(" SG_ a : 0|9@1+ (1,0) [0|0] \"\" X\n SG_ b : 8|8@1+ (1,0) [0|0] \"\" X\n");
    let findings = check(&parse(&text));
    assert_eq!(findings.len(), 1);
    assert_eq!(findings[0].text, "Msg.b shares bits with a");
}

#[test]
fn multiplexed_signals_may_share_bits_only_across_cases() {
    let signals = |second: &str| {
        message(&format!(
            " SG_ sel M : 0|8@1+ (1,0) [0|0] \"\" X\n SG_ a m1 : 8|8@1+ (1,0) [0|0] \"\" X\n \
             SG_ b {second} : 8|8@1+ (1,0) [0|0] \"\" X\n"
        ))
    };
    assert!(rules(&signals("m2")).is_empty());
    assert_eq!(rules(&signals("m1")), ["overlap"]);
    assert_eq!(rules(&signals("")), ["overlap"]);
}

#[test]
fn finds_signals_that_leave_the_frame() {
    // Big-endian signals grow towards higher bytes from their start bit.
    let text = message(" SG_ a : 63|16@0+ (1,0) [0|0] \"\" X\n");
    assert_eq!(rules(&text), ["out-of-frame"]);
}

#[test]
fn finds_values_that_the_bits_cannot_hold() {
    let text = message(" SG_ a : 0|8@1+ (0.5,0) [0|200] \"\" X\n");
    let findings = check(&parse(&text));
    assert_eq!((findings[0].rule, errors(&findings)), ("range", 0));
}

#[test]
fn finds_mistakes_that_would_break_the_c_code() {
    let case = |text: &str| rules(&message(text));
    let a = " SG_ a : 0|8@1+ (1,0) [0|0] \"\" X\n";
    let upper = " SG_ A : 8|8@1+ (1,0) [0|0] \"\" X\n";
    assert_eq!(case(&format!("{a}{upper}")), ["duplicate-name"]);
    assert_eq!(
        case(" SG_ a : 0|8@1+ (0,0) [0|0] \"\" X\n"),
        ["zero-factor"]
    );
    assert_eq!(case(" SG_ a : 0|0@1+ (1,0) [0|0] \"\" X\n"), ["width"]);
    assert_eq!(case(" SG_ a m1 : 0|8@1+ (1,0) [0|0] \"\" X\n"), ["mux"]);
    let small = " SG_ s M : 8|1@1+ (1,0) [0|0] \"\" X\n SG_ a m2 : 0|8@1+ (1,0) [0|0] \"\" X\n";
    assert_eq!(case(small), ["mux"]);
}

#[test]
fn standard_and_extended_ids_do_not_collide() {
    assert!(rules("BO_ 1 A: 8 X\nBO_ 2147483649 B: 8 X\n").is_empty());
    assert_eq!(rules("BO_ 1 A: 8 X\nBO_ 1 B: 8 X\n"), ["duplicate-id"]);
}

#[test]
fn values_for_a_missing_signal_are_only_a_warning() {
    let findings = check(&parse("BO_ 1 A: 8 X\nVAL_ 1 gone 0 \"Off\";\n"));
    assert_eq!((findings.len(), errors(&findings)), (1, 0));
}
