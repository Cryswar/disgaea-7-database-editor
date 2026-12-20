use crate::CmlString;
use makaikit_databases_serde::DatabaseRecord;
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct QuestCondition {
    pub unknown: [i64; 5],
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RewardCondition {
    pub unknown: [i64; 5],
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct QuestData {
    #[serde(rename = "ID")]
    pub id: i32,
    pub enum_name: String,
    pub view_id: i32,
    pub name: CmlString,
    pub quest_content_string: Vec<CmlString>,
    pub quest_content_icon: i32,
    pub help_text: Vec<CmlString>,
    pub client_text: CmlString,
    pub is_fix: i32,

    pub cond_on_flag: Vec<i32>,
    pub cond_off_flag: Vec<i32>,
    pub open_flag: i32,
    pub under_order_flag: Vec<i32>,
    pub clear_on_flag: Vec<i32>,
    pub clear_off_flag: Vec<i32>,

    pub pop_rate: i32,
    pub quest_rank: i32,
    pub quest_type: i32,
    pub quest_condition: Vec<QuestCondition>,
    pub reward_type: i32,
    pub reward_condition: Vec<RewardCondition>,
    pub permanently_clear_check_flag: i32,
    pub permanently_clear_check_flag_2: i32,
    pub after_second_clear_reward_hl: i64,
    pub is_progress_notification_enabled: i32,
    pub notification_interval: i32,
    pub scale_exponential: i32,
    pub progression_text: CmlString,

    pub version: i32,
    pub region: u32,
    pub product: u32,
    pub platform: u32,
}

impl DatabaseRecord for QuestData {
    fn database_id(&self) -> i32 {
        self.id
    }

    fn database_enum_name(&self) -> &str {
        &self.enum_name
    }
}
