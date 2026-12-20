use crate::CmlString;
use makaikit_databases_serde::DatabaseRecord;
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct DLCShopData {
    #[serde(rename = "ID")]
    pub id: i32,
    pub enum_name: String,
    pub comment: String,
    pub sort_id: i32,
    pub label: String,
    pub entitlement_id: String,
    pub label_ps5: String,
    pub entitlement_id_ps5: String,
    pub add_contents_index: i32,
    pub item_id: String,
    pub item_app_id: String,
    pub item_def_id: String,
    pub flag_no: i32,
    pub is_add_contents: i32,
    pub is_multiple: i32,
    pub is_complete: i32,
    pub name: CmlString,
    pub receive_name: CmlString,
    pub receive_message: CmlString,
    pub help: CmlString,
    pub enable_text: CmlString,
    pub disable_text: CmlString,
    pub contents_id: i32,
    pub release_date: i32,


    pub version: i32,
    pub region: u32,
    pub product: u32,
    pub platform: u32,
}

impl DatabaseRecord for DLCShopData {
    fn database_id(&self) -> i32 {
        self.id
    }

    fn database_enum_name(&self) -> &str {
        &self.enum_name
    }
}
