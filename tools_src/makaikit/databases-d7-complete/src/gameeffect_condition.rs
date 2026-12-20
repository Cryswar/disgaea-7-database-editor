use makaikit_databases_serde::DatabaseRecord;
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct GameEffectConditionData {
    pub id: i32,
    pub enum_name: String,
    pub name: String,
    pub is_effect_visible: i32,
}

impl DatabaseRecord for GameEffectConditionData {
    fn database_id(&self) -> i32 {
        self.id
    }

    fn database_enum_name(&self) -> &str {
        &self.enum_name
    }
}