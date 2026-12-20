// SPDX-License-Identifier: GPL-3.0-or-later
//! d7db-tool — database helper for the D7 Database Editor.
//!
//! Usage:
//!   d7db-tool tables
//!       One table name per line (every table the D7 modloader repacks).
//!   d7db-tool dump <data.dat> <out_dir>
//!       Writes <out_dir>/<table>.json (a compact JSON array of records, in
//!       archive order) for every table. Prints `TABLE <name> <count>` lines.
//!   d7db-tool check <table> <rows.json>
//!       <rows.json> holds a JSON array of records. Each one is deserialized
//!       with the exact struct the modloader uses for
//!       mods/<mod>/databases/<table>/*.json. Prints a JSON array with one
//!       entry per record: {"ok":true} or {"ok":false,"error":"..."}.
//!
//! Exit codes: 0 ok, 1 a check failed, 2 usage / IO error.

use std::fs::File;
use std::io::{BufReader, BufWriter, Read, Seek, Write};
use std::path::Path;

use makaikit_databases_d7::*;
use makaikit_databases_serde::DatabaseRecord;
use makaikit_fafullfs::Archive;
use serde::{de::DeserializeOwned, Serialize};

type DumpFn = fn(&mut Archive<BufReader<File>>, &str, &Path) -> Result<usize, String>;
type CheckFn = fn(&serde_json::Value) -> Result<(), String>;

struct Table {
    name: &'static str,
    dump: DumpFn,
    check: CheckFn,
}

fn find_entry<R: Read + Seek>(archive: &mut Archive<R>, name: &str) -> Result<usize, String> {
    let wanted = format!("data/database/{name}.dat");
    for index in 0..archive.len() {
        let entry = archive
            .get_file(index)
            .unwrap()
            .map_err(|e| format!("archive entry {index}: {e}"))?;
        if entry.path().to_str().map(|p| p.replace('\\', "/")) == Ok(wanted.clone()) {
            return Ok(index);
        }
    }
    Err(format!("{wanted} not found in archive"))
}

fn dump<T>(archive: &mut Archive<BufReader<File>>, name: &str, out_dir: &Path) -> Result<usize, String>
where
    T: DeserializeOwned + Serialize + DatabaseRecord,
{
    let index = find_entry(archive, name)?;
    let entry = archive
        .get_file(index)
        .unwrap()
        .map_err(|e| format!("{name}: {e}"))?;
    let records = makaikit_databases_serde::decode_database::<_, T>(entry)
        .map_err(|e| format!("unable to decode {name}: {e}"))?;
    let path = out_dir.join(format!("{name}.json"));
    let file = File::create(&path).map_err(|e| format!("{}: {e}", path.display()))?;
    let mut writer = BufWriter::new(file);
    serde_json::to_writer(&mut writer, &records).map_err(|e| format!("{name}: {e}"))?;
    writer.flush().map_err(|e| format!("{name}: {e}"))?;
    Ok(records.len())
}

fn check<T: DeserializeOwned>(value: &serde_json::Value) -> Result<(), String> {
    serde_json::from_value::<T>(value.clone()).map(|_| ()).map_err(|e| e.to_string())
}

macro_rules! tables {
    ($($name:literal => $ty:ty),* $(,)?) => {
        &[$(Table { name: $name, dump: dump::<$ty>, check: check::<$ty> }),*]
    };
}

// Same list (and order) as repack_databases() in modloader-d7; `calc` is not repacked.
const TABLES: &[Table] = tables! {
    "act" => ActData,
    "acteffect" => ActEffectData,
    "actfeature" => ActFeatureData,
    "actlearn" => ActLearnData,
    "actmap" => ActMapData,
    "ai" => AiData,
    "aiparts" => AiPartsData,
    "anime" => AnimeData,
    "animebank" => AnimeBankData,
    "archive" => ArchiveData,
    "area" => AreaData,
    "battleflag" => BattleFlagData,
    "bgm" => BgmData,
    "bu" => BuData,
    "characlass" => CharaClassData,
    "character" => CharaData,
    "charafeature" => CharaFeatureData,
    "charahelp" => CharaHelpData,
    "charazukan" => CharaZukanData,
    "cheatsetting" => CheatSettingData,
    "demo" => DemoData,
    "dlc_contents" => DLCContentsData,
    "dlc_delivery" => DLCDeliveryData,
    "dlc_deliveryhelp" => DLCDeliveryHelpData,
    "dlc_shop" => DLCShopData,
    "doping" => DopingData,
    "drink" => DrinkData,
    "dungeon" => DungeonData,
    "enemycreatetable" => EnemyCreateTableData,
    "evility" => EvilityData,
    "evility_capacity" => EvilityCapacityData,
    "gamedefine" => GameDefineData,
    "gameeffect" => GameEffectData,
    "gameeffect_condition" => GameEffectConditionData,
    "gameeffect_effect" => GameEffectEffectData,
    "gameflag" => GameFlagData,
    "geoeffect" => GeoEffectData,
    "geopanel" => GeoPanelData,
    "group" => GroupData,
    "hospitalgacha" => HospitalGachaData,
    "icon" => IconData,
    "innocentaffinity" => InnocentAffinityData,
    "innocent" => InnocentData,
    "item" => ItemData,
    "itemcustom" => ItemCustomData,
    "itemeffect" => ItemEffectData,
    "itemfeature" => ItemFeatureData,
    "itemshoplineup" => ItemShopLineupData,
    "itemstrengthen" => ItemStrengthenData,
    "itemtype" => ItemTypeData,
    "job" => JobData,
    "makaijingi" => MakaiJingiData,
    "map" => MapData,
    "model" => ModelData,
    "modelinfo" => ModelInfoData,
    "modelsequence" => ModelSeqData,
    "modelsequencelist_record" => ModelSeqListRecordData,
    "modelsequencetype" => ModelSeqTypeData,
    "personality" => PersonalityData,
    "placement_battle" => PlacementBattle,
    "placement_character" => PlacementCharacter,
    "placement_town" => PlacementTown,
    "quest" => QuestData,
    "randomname" => RandomNameData,
    "se" => SeData,
    "scripttype" => ScriptTypeData,
    "senator" => SenatorData,
    "shoprank" => ShopRankData,
    "sounddefine" => SoundDefineData,
    "stage" => StageData,
    "stagemission" => StageMissionData,
    "stagemissionlist" => StageMissionListData,
    "stagemissionreward" => StageMissionRewardData,
    "string" => StringData,
    "talk" => TalkData,
    "texture" => TextureData,
    "voice" => VoiceData,
    "voicetype" => VoiceTypeData,
    "wish" => WishData,
};

fn usage() -> ! {
    eprintln!("usage: d7db-tool tables | dump <data.dat> <out_dir> | check <table> <rows.json> | extract <archive.dat> <out_dir> <path>...");
    std::process::exit(2);
}

fn fail(message: String) -> ! {
    eprintln!("{message}");
    std::process::exit(2);
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match args.first().map(String::as_str) {
        Some("tables") => {
            for table in TABLES {
                println!("{}", table.name);
            }
        }
        Some("dump") if args.len() == 3 => {
            let out_dir = Path::new(&args[2]);
            std::fs::create_dir_all(out_dir).unwrap_or_else(|e| fail(format!("{}: {e}", out_dir.display())));
            let file = File::open(&args[1]).unwrap_or_else(|e| fail(format!("{}: {e}", args[1])));
            let mut archive =
                Archive::open(BufReader::new(file)).unwrap_or_else(|e| fail(format!("{}: {e}", args[1])));
            let mut errors = 0;
            for table in TABLES {
                match (table.dump)(&mut archive, table.name, out_dir) {
                    Ok(count) => println!("TABLE {} {count}", table.name),
                    Err(e) => {
                        errors += 1;
                        println!("ERROR {} {e}", table.name);
                    }
                }
            }
            std::process::exit(if errors == 0 { 0 } else { 1 });
        }
        Some("extract") if args.len() >= 4 => {
            // Copy files out of a FAFULLFS archive. A requested path without an extension
            // matches any extension ("data/texture/icon_skill" -> "data/texture/icon_skill.nltx").
            let out_dir = Path::new(&args[2]);
            let file = File::open(&args[1]).unwrap_or_else(|e| fail(format!("{}: {e}", args[1])));
            let mut archive =
                Archive::open(BufReader::new(file)).unwrap_or_else(|e| fail(format!("{}: {e}", args[1])));
            let wanted: Vec<String> = args[3..].iter().map(|p| p.replace('\\', "/").to_lowercase()).collect();
            let mut found = vec![false; wanted.len()];
            for index in 0..archive.len() {
                let mut entry = match archive.get_file(index).unwrap() {
                    Ok(e) => e,
                    Err(_) => continue,
                };
                let path = entry.path().to_string_lossy().replace('\\', "/");
                let lower = path.to_lowercase();
                let stem = match lower.rfind('.') {
                    Some(dot) if dot > lower.rfind('/').unwrap_or(0) => lower[..dot].to_string(),
                    _ => lower.clone(),
                };
                for (i, want) in wanted.iter().enumerate() {
                    if *want == lower || *want == stem {
                        let dest = out_dir.join(&path);
                        if let Some(parent) = dest.parent() {
                            let _ = std::fs::create_dir_all(parent);
                        }
                        let mut out = File::create(&dest).unwrap_or_else(|e| fail(format!("{}: {e}", dest.display())));
                        std::io::copy(&mut entry, &mut out).unwrap_or_else(|e| fail(format!("{}: {e}", dest.display())));
                        println!("FILE {path}");
                        found[i] = true;
                        break;
                    }
                }
            }
            for (i, ok) in found.iter().enumerate() {
                if !ok {
                    println!("MISSING {}", args[3 + i]);
                }
            }
        }
        Some("check") if args.len() == 3 => {
            let Some(table) = TABLES.iter().find(|t| t.name == args[1]) else {
                fail(format!("unknown table {}", args[1]));
            };
            let text = std::fs::read_to_string(&args[2]).unwrap_or_else(|e| fail(format!("{}: {e}", args[2])));
            let rows: Vec<serde_json::Value> = serde_json::from_str(text.trim_start_matches('\u{feff}'))
                .unwrap_or_else(|e| fail(format!("{}: {e}", args[2])));
            let mut failed = false;
            let results: Vec<serde_json::Value> = rows
                .iter()
                .map(|row| match (table.check)(row) {
                    Ok(()) => serde_json::json!({ "ok": true }),
                    Err(error) => {
                        failed = true;
                        serde_json::json!({ "ok": false, "error": error })
                    }
                })
                .collect();
            println!("{}", serde_json::Value::Array(results));
            std::process::exit(failed as i32);
        }
        _ => usage(),
    }
}
