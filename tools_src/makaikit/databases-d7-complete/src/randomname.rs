use crate::CmlString;
use makaikit_databases_serde::DatabaseRecord;
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RandomNameData {
    pub id: i32,
    pub r#type: i32,
    pub name: CmlString,
    /// Added in Disgaea 7 Complete (Dec 2026).
    #[serde(default)] // absent from mod JSON written before the update
    pub is_add130: i32,
    
    pub version: i32,
    pub region: u32,
    pub product: u32,
    pub platform: u32,
}

impl DatabaseRecord for RandomNameData {
    fn database_id(&self) -> i32 {
        self.id
    }

    fn database_enum_name(&self) -> &str {
        ""
    }
}
