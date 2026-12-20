use makaikit_databases_serde::DatabaseRecord;
use serde::{Deserialize, Serialize};
use serde_big_array::BigArray;

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct VoiceData {
    #[serde(rename = "ID")]
    pub id: i32,
    pub enum_name: String,
    pub version: i32,
    pub region: u32,
    pub product: u32,

    pub voice_id: i32,
    pub volume: i32,
    pub volume_en: i32,
    pub personality: Vec<i32>,

    #[serde(with = "BigArray")]
    pub table: [i32; 42], // 41 before Disgaea 7 Complete (Dec 2026)
    
    pub condition_on_flag: Vec<i32>,
    pub condition_off_flag: Vec<i32>,
    pub comment: String,
}

impl DatabaseRecord for VoiceData {
    fn database_id(&self) -> i32 {
        self.id
    }

    fn database_enum_name(&self) -> &str {
        &self.enum_name
    }
}
