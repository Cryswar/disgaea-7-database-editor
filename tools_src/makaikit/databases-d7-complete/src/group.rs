use crate::CmlString;
use makaikit_databases_serde::DatabaseRecord;
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct LvInfo {
    pub lv: i32,
    pub need_exp: i64,
    pub help_text: CmlString,
    pub capacity: i32,
    pub value: [i32; 4],
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct GroupData {
    #[serde(rename = "ID")]
    pub id: i32,
    pub enum_name: String,
    pub name: CmlString,
    pub help_text: CmlString,
    pub open_text: CmlString,
    pub open_flag: i32,
    pub is_system: i32,
    pub icon_id: i32,
    pub lv_info: Vec<LvInfo>,
    pub version: i32,
    pub region: u32,
    pub product: u32,
    pub platform: u32,
}

impl DatabaseRecord for GroupData {
    fn database_id(&self) -> i32 {
        self.id
    }

    fn database_enum_name(&self) -> &str {
        &self.enum_name
    }
}
