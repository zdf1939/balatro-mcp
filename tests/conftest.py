from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MOD = ROOT / "mods" / "BalatroMCP" / "balatro_mcp"


@pytest.fixture
def game():
    from lupa.lua51 import LuaRuntime
    lua = LuaRuntime(unpack_returned_tuples=True)
    lua.execute('''
        test_time = 1
        love = {timer={getTime=function() return test_time end}}
        G = {STATES={MENU=1,BLIND_SELECT=2,SELECTING_HAND=3,ROUND_EVAL=4,SHOP=5,GAME_OVER=6},
            STATE=1, STAGE=1, STAGES={RUN=1}, SETTINGS={paused=false,language="zh_CN"},
            CONTROLLER={locks={}}, E_MANAGER={queues={base={}}},
            GAME={dollars=10,bankrupt_at=0,blind_on_deck="Small",used_vouchers={},
                shop={joker_max=0},
                current_round={dollars=5,hands_left=4,discards_left=3,reroll_cost=5},
                round_resets={ante=1,blind_choices={Small="bl_small",Boss="bl_boss"},blind_states={Small="Select"}},
                hands={Pair={level=1,chips=10,mult=2}}},
            FUNCS={}, hand={cards={},highlighted={}}, jokers={cards={},config={card_limit=1}},
            consumeables={cards={},config={card_limit=1}}, deck={cards={}},discard={cards={}}}
        function G.E_MANAGER:add_event(event) table.insert(self.queues.base,event) end
        Event=function(event) return event end
        function G.hand:unhighlight_all()
            for _,card in ipairs(self.cards) do card.highlighted=false end
            self.highlighted={}
        end
        function G.hand:add_to_highlighted(card)
            card.highlighted=true; table.insert(self.highlighted,card)
        end
        function finish_events()
            local queue=G.E_MANAGER.queues.base; G.E_MANAGER.queues.base={}
            for _,event in ipairs(queue) do if event.func then event.func() end end
            BalatroMCP.frame=BalatroMCP.frame+3
            BalatroMCP.actions.update(BalatroMCP)
        end
        function make_card(set,cost)
            return {ability={set=set,extra={chips=30}},config={center={key="j_test",name="Test"}},
                cost=cost or 2,sell_cost=1,base={},highlighted=false}
        end
        native_calls={}
        G.FUNCS.can_continue=function(e) assert(e.config.func); return G.SAVED_GAME ~= nil end
        G.FUNCS.start_run=function() native_calls.start_run=(native_calls.start_run or 0)+1; G.STATE=2 end
        G.FUNCS.cash_out=function(e) assert(e.config.button=="cash_out"); native_calls.cash_out=true; G.STATE=5; G.shop={children={}}; G.shop_jokers={cards={}} end
        G.FUNCS.skip_blind=function(e) assert(e.UIBox); native_calls.skip_blind=true; G.GAME.blind_on_deck="Big" end
        G.FUNCS.can_buy=function(e) if e.config.ref_table.cost <= G.GAME.dollars then e.config.button="buy_from_shop" end end
        G.FUNCS.can_redeem=G.FUNCS.can_buy
        G.FUNCS.can_play=function(e) if #G.hand.highlighted>0 and not G.GAME.blind.block_play then e.config.button="play_cards_from_highlighted" end end
        G.FUNCS.can_discard=function(e) if #G.hand.highlighted>0 and G.GAME.current_round.discards_left>0 then e.config.button="discard_cards_from_highlighted" end end
        G.FUNCS.play_cards_from_highlighted=function() native_calls.play=(native_calls.play or 0)+1 end
        G.FUNCS.buy_from_shop=function() native_calls.buy=(native_calls.buy or 0)+1 end
        G.GAME.blind={}
        BalatroMCP={version="0.2.0",instance_id="fixture-instance",frame=0}
    ''')
    for name in ("json", "util", "policy", "observations", "library", "telemetry", "state", "actions"):
        lua.globals().BalatroMCP["JSON" if name == "json" else name] = lua.execute((MOD / (name + ".lua")).read_text(encoding="utf-8"))
    return lua
