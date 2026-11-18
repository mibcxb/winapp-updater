use base64::Engine;
use ed25519_dalek::{Signature, VerifyingKey};
use serde_json::Value;

use crate::error::CatalogError;
use crate::types::KeyEntry;

fn format_float_python(value: f64) -> String {
    let scientific = format!("{:e}", value);
    let (mantissa, exponent) = scientific
        .split_once('e')
        .expect("scientific format always contains an exponent");
    let exponent: i32 = exponent.parse().expect("valid float exponent");
    if (-4..16).contains(&exponent) {
        let mut fixed = format!("{}", value);
        if !fixed.contains('.') {
            fixed.push_str(".0");
        }
        fixed
    } else {
        let sign = if exponent < 0 { '-' } else { '+' };
        format!("{mantissa}e{sign}{:02}", exponent.unsigned_abs())
    }
}

pub fn canonical_bytes(value: &Value) -> Vec<u8> {
    fn write(out: &mut String, value: &Value) {
        match value {
            Value::Object(map) => {
                let mut keys: Vec<&String> = map.keys().collect();
                keys.sort();
                out.push('{');
                for (index, key) in keys.iter().enumerate() {
                    if index > 0 {
                        out.push(',');
                    }
                    out.push_str(&serde_json::to_string(key).unwrap());
                    out.push(':');
                    write(out, &map[*key]);
                }
                out.push('}');
            }
            Value::Array(items) => {
                out.push('[');
                for (index, item) in items.iter().enumerate() {
                    if index > 0 {
                        out.push(',');
                    }
                    write(out, item);
                }
                out.push(']');
            }
            Value::Number(number) => {
                if number.is_f64() {
                    out.push_str(&format_float_python(
                        number.as_f64().expect("f64 number has f64 value"),
                    ));
                } else {
                    out.push_str(&number.to_string());
                }
            }
            other => out.push_str(&serde_json::to_string(other).unwrap()),
        }
    }
    let mut out = String::new();
    write(&mut out, value);
    out.into_bytes()
}

pub fn verify_signed(doc: &Value, keyring: &[KeyEntry]) -> Result<(), CatalogError> {
    let signature = doc.get("signature").ok_or(CatalogError::Signature)?;
    if signature.get("alg").and_then(Value::as_str) != Some("ed25519") {
        return Err(CatalogError::Signature);
    }
    let key_id = signature
        .get("key_id")
        .and_then(Value::as_str)
        .ok_or(CatalogError::Signature)?;
    let entry = keyring
        .iter()
        .find(|k| k.key_id == key_id)
        .ok_or(CatalogError::Signature)?;
    let raw_sig = base64::engine::general_purpose::STANDARD
        .decode(
            signature
                .get("value")
                .and_then(Value::as_str)
                .ok_or(CatalogError::Signature)?,
        )
        .map_err(|_| CatalogError::Signature)?;
    let sig_bytes: [u8; 64] = raw_sig.try_into().map_err(|_| CatalogError::Signature)?;
    let signature = Signature::from_bytes(&sig_bytes);
    let raw_key = base64::engine::general_purpose::STANDARD
        .decode(&entry.public_key_b64)
        .map_err(|_| CatalogError::Signature)?;
    let key_bytes: [u8; 32] = raw_key.try_into().map_err(|_| CatalogError::Signature)?;
    let key = VerifyingKey::from_bytes(&key_bytes).map_err(|_| CatalogError::Signature)?;
    let mut payload = doc.clone();
    payload
        .as_object_mut()
        .ok_or(CatalogError::Signature)?
        .remove("signature");
    key.verify_strict(&canonical_bytes(&payload), &signature)
        .map_err(|_| CatalogError::Signature)
}

#[cfg(test)]
mod tests {
    use super::canonical_bytes;

    #[test]
    fn canonical_sorts_keys_and_keeps_unicode() {
        let value = serde_json::json!({"b": 1, "a": {"d": 2, "c": 3}, "名": "值"});
        assert_eq!(
            String::from_utf8(canonical_bytes(&value)).unwrap(),
            r#"{"a":{"c":3,"d":2},"b":1,"名":"值"}"#
        );
    }

    #[test]
    fn canonical_matches_python_float_formatting() {
        let value = serde_json::json!({
            "a": 1e-5, "b": 1.2345e-5, "c": 1e16, "d": 1e15, "e": 1.0, "f": 0.0
        });
        assert_eq!(
            String::from_utf8(canonical_bytes(&value)).unwrap(),
            r#"{"a":1e-05,"b":1.2345e-05,"c":1e+16,"d":1000000000000000.0,"e":1.0,"f":0.0}"#
        );
    }
}
