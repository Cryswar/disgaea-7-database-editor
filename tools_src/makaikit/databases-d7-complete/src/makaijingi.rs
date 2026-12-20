use crate::CmlString;
use makaikit_databases_serde::DatabaseRecord;
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MakaiJingiData {
    #[serde(rename = "ID")]
    pub id: i32,

    pub enum_name: String,
    pub comment: String,
    pub help: CmlString,
    pub gauge_value_increase_condition_text: CmlString,
    pub act_id: i32,
    pub add_act_id: i32,
    pub weapon_item_id: i32,
    pub increasing_conditions: i32,
    pub add_val: i32,

    pub version: i32,
    pub region: u32,
    pub product: u32,
    pub platform: u32,
}

impl DatabaseRecord for MakaiJingiData {
    fn database_id(&self) -> i32 {
        self.id
    }

    fn database_enum_name(&self) -> &str {
        &self.enum_name
    }
}