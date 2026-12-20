use makaikit_databases_serde::DatabaseRecord;
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct GiantInfo {
    pub deploy_pos_x: i32,
    pub deploy_pos_z: i32,
    pub deploy_rot: i32,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MapData {
    #[serde(rename = "ID")]
    pub id: i32,
    pub enum_name: String,
    pub comment: String,
    pub ref_id: i32,
    pub map_file_name: String,
    pub bg_model_id: i32,
    pub pos_offset_min_x: i32,
    pub pos_offset_max_x: i32,
    pub pos_offset_min_z: i32,
    pub pos_offset_max_z: i32,
    pub size_offset_x: i32,
    pub size_offset_z: i32,
    pub base_height: i32,
    pub fix_shadow_depth_ratio: f32,
    pub disable_shadow: i32,
    pub is_use_model_actor: i32,
    pub giant_camera_pos_x: f32,
    pub giant_camera_pos_y: f32,
    pub giant_camera_pos_z: f32,
    pub giant_info: [GiantInfo; 4],
    pub water_param_id: i32,

    pub version: i32,
    pub region: u32,
    pub product: u32,
    pub platform: u32,
}

impl DatabaseRecord for MapData {
    fn database_id(&self) -> i32 {
        self.id
    }

    fn database_enum_name(&self) -> &str {
        &self.enum_name
    }
}
