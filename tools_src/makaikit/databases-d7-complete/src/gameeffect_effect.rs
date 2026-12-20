use crate::CmlString;
use makaikit_databases_serde::DatabaseRecord;
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct GameEffectEffectData {
    #[serde(rename = "ID")]
    pub id: i32,

    pub enum_name: String,
    pub name: String,
    pub effect_icon_id: i32,
    pub effect_name_text: CmlString,
    pub effect_text: CmlString,
    pub calc_type: i32,
    pub arg_type: i32,
    // Added in Disgaea 7 Complete (Dec 2026):
    #[serde(default)] // absent from mod JSON written before the update
    pub is_limit: i32,
    #[serde(default)]
    pub val_min: i32,
    #[serde(default)]
    pub val_max: i32,
    pub is_effect_visible: i32,
    pub is_plus_buff: i32,
    pub plus_enable: i32,
}

impl DatabaseRecord for GameEffectEffectData {
    fn database_id(&self) -> i32 {
        self.id
    }

    fn database_enum_name(&self) -> &str {
        &self.enum_name
    }
}