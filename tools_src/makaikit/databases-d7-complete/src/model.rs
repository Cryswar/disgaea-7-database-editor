use makaikit_databases_serde::DatabaseRecord;
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ExternalInfo {
    pub node_name: String,
    pub scale:i32,
    pub rot_x: i32,
    pub rot_y: i32,
    pub rot_z: i32,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PartsInfo {
    pub slot: i32,
    pub node_name: String,
    pub model_id: i32,
    pub is_invisible: i32,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct TextureInfo {
    pub folder_name: String,
    pub part: i32,
    pub base: i32,
    pub file_name: [String; 24],
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ModelData {
    pub id: i32,
    pub enum_name: String,
    pub comment: String,
    pub model_file_name: String,
    pub anime_file_name: String,
    pub r#type: i32,
    pub scale: i32,
    pub is_use_camera: i32,
    pub parts: Vec<PartsInfo>,
    pub external: Vec<ExternalInfo>,
    pub texture_info: Vec<TextureInfo>,
    pub ramp_max_index: [i32; 24],

    pub version: i32,
    pub region: u32,
    pub product: u32,
    pub platform: u32,
}

impl DatabaseRecord for ModelData {
    fn database_id(&self) -> i32 {
        self.id
    }

    fn database_enum_name(&self) -> &str {
        &self.enum_name
    }
}
