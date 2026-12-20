use crate::{CmlString};
use makaikit_databases_serde::DatabaseRecord;
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PlacementCharacter {
    pub id: i32,
    pub enum_name: String,
    pub comment: String,
    pub ref_id: i32,
    pub character_id: i32,
    pub level: i32,
    pub is_level_change: i32,
    pub npc_type: i32,
    pub ai_type: i32,
    pub colour: i32,
    pub personality_id: i32,
    pub magic_attribute: i32,
    pub name: CmlString,
    pub tribal_name: CmlString,
    pub act_list: Vec<i32>,
    pub evility_list: Vec<i32>,
    pub equip_id: [i32; 4],
    pub equip_custom_id: [i32; 4],
    pub hp_correction: i32,
    pub sp_correction: i32,
    pub param_correction: [i32; 6],
    pub boss_flag: i32,
    pub reinforcement_id: i32,
    pub geo_color: i32,
    pub geo_effect: i32,
    pub feature: Vec<i32>,

    pub version: i32,
    pub region: u32,
    pub product: u32,
    pub platform: u32,
}

impl DatabaseRecord for PlacementCharacter {
    fn database_id(&self) -> i32 {
        self.id
    }

    fn database_enum_name(&self) -> &str {
        &self.enum_name
    }
}
