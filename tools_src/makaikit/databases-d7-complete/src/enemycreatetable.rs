use makaikit_databases_serde::DatabaseRecord;
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct TableData {
    pub chara_id: i32,
    pub rank_lowest: i32,
    pub rank_highest: i32,
    pub probability: i32,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct EnemyCreateTableData {
    #[serde(rename = "ID")]
    pub id: i32,
    pub enum_name: String,
    pub comment: String,
    pub table_data: Vec<TableData>,

    pub version: i32,
    pub region: u32,
    pub product: u32,
    pub platform: u32,
}

impl DatabaseRecord for EnemyCreateTableData {
    fn database_id(&self) -> i32 {
        self.id
    }

    fn database_enum_name(&self) -> &str {
        &self.enum_name
    }
}
