use makaikit_databases_serde::DatabaseRecord;
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct DrawInfo {
    pub x: f32,
    pub y: f32,
    pub w: f32,
    pub h: f32,
    pub draw_w: f32,
    pub draw_h: f32,
    pub offset_x: f32,
    pub offset_y: f32,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct IconData {
    #[serde(rename = "ID")]
    pub id: i32,
    pub enum_name: String,
    pub comment: String,
    pub texture_id: i32,
    pub draw_info: [DrawInfo; 7], // per language; 6 before Disgaea 7 Complete (Dec 2026)

    pub version: i32,
    pub region: u32,
    pub product: u32,
    pub platform: u32,
}

impl DatabaseRecord for IconData {
    fn database_id(&self) -> i32 {
        self.id
    }

    fn database_enum_name(&self) -> &str {
        &self.enum_name
    }
}
