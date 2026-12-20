use crate::CmlString;
use makaikit_databases_serde::DatabaseRecord;
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct StageMissionData {
    pub id: i32,
    pub enum_name: String,
    pub ini_name: String,
    pub name: CmlString,
    pub detail_text: CmlString,
    pub cond: i32,
    pub cond_arg: Vec<i64>,
    pub judge: i32,

    pub version: i32,
    pub region: u32,
    pub product: u32,
    pub platform: u32,
}

impl DatabaseRecord for StageMissionData {
    fn database_id(&self) -> i32 {
        self.id
    }

    fn database_enum_name(&self) -> &str {
        &self.enum_name
    }
}
