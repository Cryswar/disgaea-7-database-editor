use crate::CmlString;
use makaikit_databases_serde::DatabaseRecord;
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SenatorData {
    #[serde(rename = "ID")]
    pub id: i32,

    pub enum_name: String,
    pub name: CmlString,
    pub ref_id: i32,
    pub chara_id: i32,
    pub lv: i32,
    pub personal: i32,
    pub voice_power: i32,
    pub appearance_rank: i32,
    pub condition: Vec<i32>,
    pub faction: i32,
    pub favorite_item: Vec<i32>,
    pub ai_type: i32,
    pub first_impression_ratio: i32,

    pub version: i32,
    pub region: u32,
    pub product: u32,
    pub platform: u32,
}

impl DatabaseRecord for SenatorData {
    fn database_id(&self) -> i32 {
        self.id
    }

    fn database_enum_name(&self) -> &str {
        &self.enum_name
    }
}