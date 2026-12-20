use crate::CmlString;
use makaikit_databases_serde::DatabaseRecord;
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ValueInfo {
    pub r#type: i32,
    pub arg: Vec<f64>,
    pub max: f32,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct TargetInfo {
    pub r#type: i32,
    pub arg: i32,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CondInfo {
    pub r#type: i32,
    pub arg: Vec<f32>,
    pub logic: i32,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct EffectInfo {
    pub r#type: i32,
    pub type_arg: i32,
    pub value: ValueInfo,
    pub target: TargetInfo,
    pub cond: Vec<CondInfo>,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ItemEffectData {
    #[serde(rename = "ID")]
    pub id: i32,

    pub enum_name: String,
    pub ini_name: String,
    pub name: CmlString,
    pub help: Vec<CmlString>,
    pub feature: Vec<i32>,
    pub icon: i32,
    pub r#type: i32,
    pub is_rare: i32,
    pub is_use_town: i32,
    pub is_use_battle: i32,
    pub is_view: i32,
    pub term_type: i32,
    pub term_value: i32,
    pub effect: Vec<EffectInfo>,
    pub version: i32,
    pub region: u32,
    pub product: u32,
    pub platform: u32,
}

impl DatabaseRecord for ItemEffectData {
    fn database_id(&self) -> i32 {
        self.id
    }

    fn database_enum_name(&self) -> &str {
        &self.enum_name
    }
}
