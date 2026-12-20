use crate::CmlString;
use makaikit_databases_serde::DatabaseRecord;
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PairData {
    pub key: i32,
    pub value: i32,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct DLCDeliveryData {
    #[serde(rename = "ID")]
    pub id: i32,
    pub enum_name: String,
    pub detail_id: i32,
    pub is_visible: i32,
    pub sort_id: i32,
    pub name: CmlString,
    pub help: CmlString,
    pub caption: CmlString,
    pub dlc_id: i32,
    pub is_use_child_item: i32,
    pub child_item: Vec<PairData>,

    pub version: i32,
    pub region: u32,
    pub product: u32,
    pub platform: u32,
}

impl DatabaseRecord for DLCDeliveryData {
    fn database_id(&self) -> i32 {
        self.id
    }

    fn database_enum_name(&self) -> &str {
        &self.enum_name
    }
}
