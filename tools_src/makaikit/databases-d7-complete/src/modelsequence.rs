use makaikit_databases_serde::DatabaseRecord;
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ModelSeqData {
    pub id: i32,

    pub version: i32,
    pub region: u32,
    pub product: u32,
    pub platform: u32,

    pub sequence_id: [i32; 20],
}

impl DatabaseRecord for ModelSeqData {
    fn database_id(&self) -> i32 {
        self.id
    }

    fn database_enum_name(&self) -> &str {
        ""
    }
}
