use makaikit_databases_serde::DatabaseRecord;
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct StageMissionRewardData {
    pub id: i32,
    pub enum_name: String,
    pub comment: String,
    pub lower: i32,
    pub upper: i32,
}

impl DatabaseRecord for StageMissionRewardData {
    fn database_id(&self) -> i32 {
        self.id
    }

    fn database_enum_name(&self) -> &str {
        &self.enum_name
    }
}
