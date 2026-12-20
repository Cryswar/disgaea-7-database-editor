use makaikit_databases_serde::DatabaseRecord;
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CalcData {
    #[serde(rename = "ID")]
    pub id: i32,

    pub comment: String,
    pub func_type: String,
    pub func_name: String,
    pub func_text: String,
    pub func_arg: Vec<String>,
    
    pub version: i32,
    pub region: u32,
    pub product: u32,
    pub platform: u32,
}

impl DatabaseRecord for CalcData {
    fn database_id(&self) -> i32 {
        self.id
    }

    fn database_enum_name(&self) -> &str {
        ""
    }
}
