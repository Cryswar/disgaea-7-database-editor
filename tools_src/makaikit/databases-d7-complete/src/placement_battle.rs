use makaikit_databases_serde::DatabaseRecord;
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PlacementBattle {
    pub id: i32,
    pub enum_name: String,
    pub comment: String,
    pub ref_id: i32,
    pub group_list: Vec<i32>,
    pub pos_x: i32,
    pub pos_z: i32,
    pub rot_y: i32,
    pub hit_radius: f32,
    pub sensor_radius: f32,
    pub activate_radius: f32,
    pub character_id: i32,
    pub group_id: i32,
    pub is_giant: i32,
    pub giant_index: i32,
    pub cond_on_flag: Vec<i32>,
    pub cond_off_flag: Vec<i32>,
    pub file_name: String,
    pub func_name: String,

    pub version: i32,
    pub region: u32,
    pub product: u32,
    pub platform: u32,
}

impl DatabaseRecord for PlacementBattle {
    fn database_id(&self) -> i32 {
        self.id
    }

    fn database_enum_name(&self) -> &str {
        &self.enum_name
    }
}
