use makaikit_databases_serde::DatabaseRecord;
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MaterialData {
    pub name: String,
    pub parameter: Vec<ParamaterInfo>
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MaterialInfo {
    pub category_id: i32,
    pub data: Vec<MaterialData>
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ParamaterInfo {
    pub name: String,
    pub r#type: i32,
    pub val_list: Vec<f32>
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ModelInfoData {
    pub id: i32,
    pub ref_id: i32,
    pub chara_id: String,
    pub chara_name: String,
    pub model_type: i32,
    pub head_name: String,
    pub head_offset: f32,
    pub material: Vec<MaterialInfo>,
    pub giant_offset_pos: [f32; 3],
    pub giant_size: f32,
    pub blend_sequence: i32,
    pub lift_layer_id: String,
    pub is_weapon_hand_blend: i32,
    pub motion_list: i32,
    pub circle_shadow_scale: f32,

    pub version: i32,
    pub region: u32,
    pub product: u32,
    pub platform: u32,
}

impl DatabaseRecord for ModelInfoData {
    fn database_id(&self) -> i32 {
        self.id
    }

    fn database_enum_name(&self) -> &str {
        ""
    }
}
