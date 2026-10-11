from macro_actions import Actions
from macro_actions import ENCODER1, ENCODER2, ENCODER3, ENCODER4, ENCODER5, ENCODER6, ENCODER7, ENCODER8
from macro_actions import LOOP_BUTTON, LEFT_BUTTON, REC_BUTTON, RIGHT_BUTTON, PLAY_BUTTON, SAVE_BUTTON, STOP_BUTTON
from macro_actions import NAV_WHEEL

import channels
import ui
import arturia_auto_mapper


def _vst_learn(unused_param_value):
    """Learn VST param"""
    arturia_auto_mapper.get_instance().ArmLearn(channels.channelNumber())


def _vst_save(unused_param_value):
    """Save VST map"""
    n = arturia_auto_mapper.get_instance().SaveOverrides(channels.channelNumber())
    ui.setHintMsg('VST map saved to project (%d slots)' % n if n else 'Nothing to save')


def _vst_clear(unused_param_value):
    """Clear VST map"""
    arturia_auto_mapper.get_instance().ClearOverrides(channels.channelNumber())

OVERRIDE_MACROS = {
    # Per-project VST map customisation (hold LOOP, press bank button 3/4/5):
    (LOOP_BUTTON, 2): _vst_learn,   # then touch a knob/fader, then move the param in the VST
    (LOOP_BUTTON, 3): _vst_save,    # store this VST's customised map in the project file
    (LOOP_BUTTON, 4): _vst_clear,   # drop the project customisation, back to global map
    # Override the default macro assignment with a custom action.
    # Examples:
    # (LOOP_BUTTON, 0): Actions.undo,      # Loop button + bank 0 maps to undo
    # (LEFT_BUTTON, 1): Actions.redo,      # Left nav button + bank 1 maps to redo
    # (RIGHT_BUTTON, 2): Actions.redo,
    # (REC_BUTTON, 3): Actions.redo,
    # (PLAY_BUTTON, 4): Actions.redo,
    # (SAVE_BUTTON, 5): Actions.redo,
    # (STOP_BUTTON, 6): Actions.redo,
    #
    # (LOOP_BUTTON, NAV_WHEEL): Actions.horizontal_zoom,
    # (LOOP_BUTTON, ENCODER1): Actions.strip_jog,
    # (LOOP_BUTTON, ENCODER2): Actions.scale_input_by(2, Actions.strip_jog),
}
