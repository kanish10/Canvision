use cangen::dbc::parse;
use cangen::diff::{diff, Impact};

const BASE: &str = "BO_ 1 Motor: 8 A\n SG_ Torque : 0|16@1- (0.1,0) [-100|100] \"Nm\" B\n \
                    SG_ State : 16|4@1+ (1,0) [0|15] \"\" B\nVAL_ 1 State 0 \"Off\";\n";

/// Impact and text of the only change between `BASE` and an edited copy.
fn change(from: &str, to: &str) -> (Impact, String) {
    let edited = BASE.replace(from, to);
    assert_ne!(edited, BASE, "the edit did nothing");
    let mut changes = diff(&parse(BASE), &parse(&edited));
    assert_eq!(changes.len(), 1, "{changes:?}");
    let change = changes.remove(0);
    (change.impact, change.text)
}

#[test]
fn identical_files_have_no_changes() {
    assert!(diff(&parse(BASE), &parse(BASE)).is_empty());
}

#[test]
fn anything_that_changes_the_meaning_of_bytes_is_breaking() {
    for (from, to) in [
        ("0|16@1-", "0|15@1-"),  // width
        ("0|16@1-", "7|16@0-"),  // byte order
        ("0|16@1-", "0|16@1+"),  // sign
        ("(0.1,0)", "(0.01,0)"), // scale
        ("(0.1,0)", "(0.1,5)"),  // offset
        ("\"Nm\"", "\"ft-lb\""), // unit
        ("BO_ 1 Motor: 8", "BO_ 1 Motor: 6"),
        ("16|4@1+", "20|4@1+"),
    ] {
        assert_eq!(change(from, to).0, Impact::Wire, "{from} -> {to}");
    }
}

#[test]
fn additions_are_compatible() {
    let added = "State : 16|4@1+ (1,0) [0|15] \"\" B\n SG_ Temp : 24|8@1+ (1,0) [0|0] \"\" B";
    let (impact, text) = change("State : 16|4@1+ (1,0) [0|15] \"\" B", added);
    assert_eq!(
        (impact, text.as_str()),
        (Impact::Compatible, "Motor.Temp was added")
    );
}

#[test]
fn a_rename_is_not_mistaken_for_a_removal() {
    let (impact, text) = change("SG_ Torque", "SG_ ShaftTorque");
    assert_eq!(impact, Impact::Source);
    assert_eq!(text, "Motor.Torque was renamed to ShaftTorque");
}

#[test]
fn removals_are_breaking_and_listed_first() {
    let old = parse(&format!("{BASE}BO_ 2 Gone: 8 A\n"));
    let new = parse(&format!("{BASE}BO_ 3 Added: 8 A\n"));
    let changes = diff(&old, &new);
    let impacts: Vec<Impact> = changes.iter().map(|c| c.impact).collect();
    assert_eq!(impacts, [Impact::Wire, Impact::Compatible]);
}
