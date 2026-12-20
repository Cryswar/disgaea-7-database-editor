use makaikit_databases_serde::DatabaseRecord;
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SeData {
    #[serde(rename = "ID")]
    pub id: i32,
    pub enum_name: String,
    pub version: i32,
    pub region: u32,
    pub product: u32,
    pub platform: u32,

    pub file_name: String,
    pub folder_name: String,
    pub volume: i32,
    pub is_loop: i32,
    pub is_resident: i32,
    pub comment: String,

}

impl DatabaseRecord for SeData {
    fn database_id(&self) -> i32 {
        self.id
    }

    fn database_enum_name(&self) -> &str {
        &self.enum_name
    }
}
