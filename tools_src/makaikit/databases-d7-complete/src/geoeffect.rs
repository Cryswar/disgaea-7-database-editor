use crate::CmlString;
use makaikit_databases_serde::DatabaseRecord;
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct GeoEffectData {
    #[serde(rename = "ID")]
    pub id: i32,

    pub enum_name: String,
    pub name: CmlString,
    pub help_text: CmlString,
    pub effect: i32,
    pub value: i32,
    // Added in Disgaea 7 Complete (Dec 2026):
    #[serde(default)] // absent from mod JSON written before the update
    pub is_duplication: i32,
    #[serde(default)]
    pub is_num: i32,
    #[serde(default)]
    pub sort_no: i32,
    pub probability: i32,
    
    pub version: i32,
    pub region: u32,
    pub product: u32,
    pub platform: u32,
}

impl DatabaseRecord for GeoEffectData {
    fn database_id(&self) -> i32 {
        self.id
    }

    fn database_enum_name(&self) -> &str {
        &self.enum_name
    }
}