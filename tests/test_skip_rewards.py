import json

import pytest

from balatro_mcp.server import project_state


def snapshot(game, expression="BalatroMCP.state.build_state(BalatroMCP)"):
    return json.loads(game.eval("BalatroMCP.JSON.encode(" + expression + ")"))


@pytest.fixture
def rewards(game):
    game.execute('''
        G.STATE=2;G.blind_select={};G.blind_prompt_box={}
        G.GAME.round_resets.blind_choices={Small="bl_small",Big="bl_big",Boss="bl_boss"}
        G.GAME.round_resets.blind_tags={Small="tag_handy",Big="tag_orbital",Boss="NEVER_SHOW_BOSS_REWARD"}
        G.GAME.hands_played=7
        G.tagid=42;G.GAME.tag_tally=3
        Tag=function() error("Reading rewards must not construct a Tag") end
        small_tag={key="tag_handy",name="Handy Tag",config={secret="NEVER_EXPORT_CONFIG"},ability={blind_type="Small"}}
        function small_tag:get_uibox_table(sprite)
            native_calls.tag_tooltip=(native_calls.tag_tooltip or 0)+1
            sprite.ability_UIBox_table={name="赏金标签",main={{{config={text="每次已出牌获得 $1，目前 $"..G.GAME.hands_played}}}}}
            return sprite
        end
        big_tag={key="tag_orbital",name="Orbital Tag",ability={blind_type="Big",orbital_hand="Full House",secret="NEVER_EXPORT_ABILITY"}}
        function big_tag:get_uibox_table(sprite)
            sprite.ability_UIBox_table={name="轨道标签",main={{{config={text="葫芦提升 3 级"}}}},
                info={{name="葫芦",{{config={text="原生附加提示"}}}}}}
            return sprite
        end
        small_node={config={id="tag_container",ref_table=small_tag}}
        big_node={config={id="tag_container",ref_table=big_tag}}
        G.blind_select_opts={small={UIRoot={children={small_node}}},big={UIRoot={children={big_node}}}}
    ''')
    return game


def test_skip_reward_has_native_name_dynamic_description_and_secondary_tooltips(rewards):
    state = snapshot(rewards)
    choices = {row["key"]: row for row in state["blind"]["choices"]}
    small, big = choices["Small"]["skip_reward"], choices["Big"]["skip_reward"]
    assert small["localized_name"] == "赏金标签" and "$7" in small["description"]
    assert small["description_status"] == "native_resolved" and small["source"] == "native_skip_tag_tooltip"
    assert big["description"] == "葫芦提升 3 级"
    assert big["tooltip_info"] == [{"name": "葫芦", "description": "原生附加提示"}]
    assert "skip_reward" not in choices["Boss"]
    encoded = json.dumps(state)
    assert "NEVER_EXPORT_CONFIG" not in encoded and "NEVER_EXPORT_ABILITY" not in encoded
    assert rewards.eval("G.tagid") == 42 and rewards.eval("G.GAME.tag_tally") == 3
    rewards.execute("G.GAME.hands_played=9")
    next_state = snapshot(rewards)
    next_small = next(row for row in next_state["blind"]["choices"] if row["key"] == "Small")
    assert "$9" in next_small["skip_reward"]["description"]
    assert state["state_token"] != next_state["state_token"]


def test_skip_reward_survives_compact_and_completed_receipts(rewards):
    state = snapshot(rewards)
    compact = project_state(state)
    assert compact["blind"]["choices"] == state["blind"]["choices"]
    rewards.execute('BalatroMCP.requests={original={request_id="original",action="start_run",status="completed"}}')
    receipt = project_state(snapshot(rewards, 'BalatroMCP.actions.result(BalatroMCP,"original")'))
    assert receipt["state"]["blind"]["choices"] == compact["blind"]["choices"]


@pytest.mark.parametrize("mask", ["hide_ability", "native_undiscovered"])
def test_masked_skip_reward_does_not_leak_internal_tag_identity(rewards, mask):
    if mask == "hide_ability":
        rewards.execute('small_tag.hide_ability=true;small_tag.get_uibox_table=function() error("Must not inspect a masked tag") end')
    else:
        rewards.execute('''
            small_tag.get_uibox_table=function(self,sprite)
                sprite.ability_UIBox_table={card_type="Undiscovered",name="未发现",main={{{config={text="原生隐藏提示"}}}}}
                return sprite
            end
        ''')
    small = next(row for row in snapshot(rewards)["blind"]["choices"] if row["key"] == "Small")
    assert small["skip_reward"]["hidden"] and "tag" not in small
    assert "key" not in small["skip_reward"]
    assert "tag_handy" not in json.dumps(small) and "Handy Tag" not in json.dumps(small)


def test_unrendered_and_covered_blind_boxes_do_not_reveal_rewards(rewards):
    rewards.execute('G.blind_select_opts.small.states={visible=false};G.blind_select_opts.big=nil')
    assert all("skip_reward" not in row for row in snapshot(rewards)["blind"]["choices"])
    rewards.execute('G.blind_select_opts.small.states=nil;G.OVERLAY_MENU={UIRoot={}}')
    assert all("skip_reward" not in row for row in snapshot(rewards)["blind"]["choices"])
    rewards.execute('G.OVERLAY_MENU=nil;G.STATE=3')
    assert all("skip_reward" not in row for row in snapshot(rewards)["blind"]["choices"])


def test_run_info_reads_rendered_tag_reference_without_ownership_restrictions(rewards):
    rewards.execute('''
        G.STATE=3
        G.OVERLAY_MENU={UIRoot={children={{config={object={UIRoot={nodes={big_node}}}}}}}}
        G.OVERLAY_MENU.UIRoot.children[2]=G.OVERLAY_MENU -- Cycle protection.
        BalatroMCP.overlay_ref=nil;BalatroMCP.overlay_kind=nil
    ''')
    choices = {row["key"]: row for row in snapshot(rewards)["blind"]["choices"]}
    assert choices["Big"]["skip_reward"]["description"] == "葫芦提升 3 级"
    assert "skip_reward" not in choices["Small"]


def test_tooltip_failure_is_explicit_and_never_reconstructs_effects(rewards):
    rewards.execute('small_tag.get_uibox_table=function() error("native unavailable") end')
    small = next(row for row in snapshot(rewards)["blind"]["choices"] if row["key"] == "Small")["skip_reward"]
    assert small["description_status"] == "native_tooltip_unavailable"
    assert "description" not in small and "config" not in small and "ability" not in small
