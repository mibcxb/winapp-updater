use std::cmp::Ordering;

#[derive(Debug, Clone, PartialEq)]
pub struct Version {
    pub nums: Vec<u64>,
    pub prerelease: bool,
    pub raw: String,
}

fn split_groups(raw: &str) -> Vec<Vec<u64>> {
    let mut groups: Vec<Vec<u64>> = Vec::new();
    let mut current: Vec<u64> = Vec::new();
    let mut chars = raw.chars().peekable();
    while let Some(ch) = chars.next() {
        if ch.is_ascii_digit() {
            let mut value = ch.to_digit(10).unwrap() as u64;
            while let Some(&next) = chars.peek() {
                if next.is_ascii_digit() {
                    value = value * 10 + next.to_digit(10).unwrap() as u64;
                    chars.next();
                } else {
                    break;
                }
            }
            current.push(value);
        } else if "._-".contains(ch) && !current.is_empty() {
            let followed_by_digit = matches!(chars.peek(), Some(d) if d.is_ascii_digit());
            if !followed_by_digit {
                groups.push(std::mem::take(&mut current));
            }
        } else if !current.is_empty() {
            groups.push(std::mem::take(&mut current));
        }
    }
    if !current.is_empty() {
        groups.push(current);
    }
    groups
}

pub fn parse(raw: &str) -> Option<Version> {
    let groups = split_groups(raw);
    let best = groups
        .into_iter()
        .max_by_key(|g| (g.len(), g.iter().copied().max().unwrap_or(0)))?;
    if best.is_empty() {
        return None;
    }
    let lower = raw.to_lowercase();
    let prerelease = ["alpha", "beta", "rc", "pre", "dev", "预览"]
        .iter()
        .any(|token| lower.contains(token));
    Some(Version {
        nums: best,
        prerelease,
        raw: raw.to_string(),
    })
}

pub fn compare(a: &Version, b: &Version) -> Ordering {
    let width = a.nums.len().max(b.nums.len());
    let mut left = a.nums.clone();
    let mut right = b.nums.clone();
    left.resize(width, 0);
    right.resize(width, 0);
    match left.cmp(&right) {
        Ordering::Equal => match (a.prerelease, b.prerelease) {
            (true, false) => Ordering::Less,
            (false, true) => Ordering::Greater,
            _ => Ordering::Equal,
        },
        other => other,
    }
}

pub fn compare_str(a: &str, b: &str) -> Option<Ordering> {
    Some(compare(&parse(a)?, &parse(b)?))
}
