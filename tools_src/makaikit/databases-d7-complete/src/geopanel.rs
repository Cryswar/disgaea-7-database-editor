use makaikit_databases_serde::DatabaseRecord;
use serde::{Deserialize, Serialize};

/// One 32-cell row of a geo panel layout (CFixArray<int,32> in Disgaea7.exe).
/// Cell value = geo panel colour; how the rows map onto the map grid is decided by the game.
#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct GeoPanelMask {
    pub data: [i32; 32],
}

/// data/database/geopanel.dat, referenced by stage.geoPanelID.
#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct GeoPanelData {
    #[serde(rename = "ID")]
    pub id: i32,

    pub enum_name: String,
    pub comment: String,
    pub mask: Vec<GeoPanelMask>,

    pub version: i32,
    pub region: u32,
    pub product: u32,
    pub platform: u32,
}

impl DatabaseRecord for GeoPanelData {
    fn database_id(&self) -> i32 {
        self.id
    }

    fn database_enum_name(&self) -> &str {
        &self.enum_name
    }
}
