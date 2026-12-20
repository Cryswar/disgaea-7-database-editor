use makaikit_databases_serde::DatabaseRecord;
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct StageMission {
    pub id: i32,
    pub select_type: i32,
    pub reward_type: i32,
    pub fixed_item_id: i32,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct StageMissionListData {
    #[serde(rename = "ID")]
    pub id: i32,
    pub enum_name: String,
    pub ref_id: i32,
    pub mission_list: Vec<StageMission>,

    pub version: i32,
    pub region: u32,
    pub product: u32,
    pub platform: u32,
}

impl DatabaseRecord for StageMissionListData {
    fn database_id(&self) -> i32 {
        self.id
    }

    fn database_enum_name(&self) -> &str {
        &self.enum_name
    }
}
