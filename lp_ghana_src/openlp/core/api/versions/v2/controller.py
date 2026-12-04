##########################################################################
# LP Ghana - Open Source Lyrics Projection                                 #
# ---------------------------------------------------------------------- #
# Copyright (c) 2008 LP Ghana Developers                                   #
# ---------------------------------------------------------------------- #
# This program is free software: you can redistribute it and/or modify   #
# it under the terms of the GNU General Public License as published by   #
# the Free Software Foundation, either version 3 of the License, or      #
# (at your option) any later version.                                    #
#                                                                        #
# This program is distributed in the hope that it will be useful,        #
# but WITHOUT ANY WARRANTY; without even the implied warranty of         #
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the          #
# GNU General Public License for more details.                           #
#                                                                        #
# You should have received a copy of the GNU General Public License      #
# along with this program.  If not, see <https://www.gnu.org/licenses/>. #
##########################################################################
"""
The :mod:`~openlp.core.api.versions.v2.controller` module provides the
API v2 endpoints for the controller.
"""

import json
import logging

from flask import jsonify, request, abort, Blueprint, Response
from PySide6 import QtCore

from openlp.core.api.lib import login_required
from openlp.core.common import ThemeLevel
from openlp.core.common.json import OpenLPJSONEncoder
from openlp.core.common.registry import Registry
from openlp.core.lib import image_to_data_uri

controller_views = Blueprint('controller', __name__)
log = logging.getLogger(__name__)


class _ThemeApiBridge(QtCore.QObject):
    """Own theme mutations on the Qt main thread.

    Flask serves Remote API requests on worker threads. Calling
    ``theme_manager.load_themes()`` or emitting theme signals there mutates
    Qt-owned widgets/renderers from the wrong thread and can hard-crash the
    process with an access violation. This object is created while the API
    module is imported during main-window bootstrap, so queued slot calls run
    on the same thread as OpenLP's UI.
    """

    @QtCore.Slot()
    def reload_themes(self):
        Registry().get('theme_manager').load_themes()

    @QtCore.Slot(str)
    def set_global_theme(self, theme):
        Registry().get('settings').setValue('themes/global theme', theme)
        Registry().get('theme_manager').theme_update_global.emit()

    @QtCore.Slot(str)
    def set_service_theme(self, theme):
        Registry().get('settings').setValue('servicemanager/service theme', theme)
        Registry().get('service_manager').theme_update_service.emit()


_THEME_API_BRIDGE = _ThemeApiBridge()


def _run_theme_slot(method: str, *args) -> None:
    """Run a theme slot on OpenLP's Qt thread, or directly in offline tests."""
    app = QtCore.QCoreApplication.instance()
    if app is None or QtCore.QThread.currentThread() == app.thread():
        getattr(_THEME_API_BRIDGE, method)(*args)
        return
    qt_args = tuple(QtCore.Q_ARG(str, value) for value in args)
    QtCore.QMetaObject.invokeMethod(
        _THEME_API_BRIDGE, method, QtCore.Qt.ConnectionType.QueuedConnection,
        *qt_args)


@controller_views.route('/live-items')
def controller_live_items():
    """
    This endpoint returns the current live service item with all slides,
    marking the currently selected slide.

    :return: JSON representation of the current live service item.
    :rtype: flask.Response
    """
    log.debug('controller-v2-live-items')
    live_controller = Registry().get('live_controller')
    current_item = live_controller.service_item
    live_item = {}
    if current_item:
        live_item = current_item.to_dict()
        live_item['slides'][live_controller.selected_row]['selected'] = True
        live_item['id'] = str(current_item.unique_identifier)
    json_live_item = json.dumps(live_item, cls=OpenLPJSONEncoder)
    return Response(json_live_item, mimetype='application/json')


@controller_views.route('/live-item')
def controller_live_item():
    """
    This endpoint returns the current live service item with the currently
    selected slide only.

    :return: JSON representation of the current live service item.
    :rtype: flask.Response
    """
    log.debug('controller-v2-live-item')
    live_controller = Registry().get('live_controller')
    current_item = live_controller.service_item
    live_item = {}
    if current_item:
        live_item = current_item.to_dict(True, live_controller.selected_row)
        live_item['id'] = str(current_item.unique_identifier)
    json_live_item = json.dumps(live_item, cls=OpenLPJSONEncoder)
    return Response(json_live_item, mimetype='application/json')


@controller_views.route('/show', methods=['POST'])
@login_required
def controller_set():
    """
    Sets the current slide in the live controller.

    :return: HTTP return code.
    :rtype: flask.Response
    """
    log.debug('controller-v2-show-post')
    data = request.json
    if not data:
        log.error('Missing request data')
        abort(400)
    num = data.get('id', -1)
    Registry().get('live_controller').slidecontroller_live_set.emit([num])
    return '', 204


@controller_views.route('/progress', methods=['POST'])
@login_required
def controller_direction():
    """
    Moves the current slide in the live controller forward or backward.

    :return: HTTP return code.
    :rtype: flask.Response
    """
    log.debug('controller-v2-progress-post')
    data = request.json
    if not data:
        log.error('Missing request data')
        abort(400)
    action = data.get('action', '').lower()
    if action not in ['next', 'previous']:
        log.error('Invalid action passed %s', action)
        abort(400)
    getattr(Registry().get('live_controller'), f'slidecontroller_live_{action}').emit()
    return '', 204


@controller_views.route('/theme-level', methods=['GET'])
@login_required
def get_theme_level():
    """
    Get the current theme level.

    :return: The current theme level.
    :rtype: flask.Response
    """
    log.debug('controller-v2-theme-level-get')
    theme_level = Registry().get('settings').value('themes/theme level')
    if theme_level == ThemeLevel.Global:
        theme_level = 'global'
    elif theme_level == ThemeLevel.Service:
        theme_level = 'service'
    elif theme_level == ThemeLevel.Song:
        theme_level = 'song'
    return jsonify(theme_level)


@controller_views.route('/theme-level', methods=['POST'])
@login_required
def set_theme_level():
    """
    Set the current theme level.

    :return: HTTP return code.
    :rtype: flask.Response
    """
    log.debug('controller-v2-theme-level-post')
    data = request.json
    if not data:
        log.error('Missing request data')
        abort(400)
    theme_level = ''
    try:
        theme_level = str(data.get("level"))
    except ValueError:
        log.error('Invalid data passed %s', theme_level)
        abort(400)
    if theme_level == 'global':
        Registry().get('settings').setValue('themes/theme level', 1)
    elif theme_level == 'service':
        Registry().get('settings').setValue('themes/theme level', 2)
    elif theme_level == 'song':
        Registry().get('settings').setValue('themes/theme level', 3)
    else:
        log.error('Unsupported data passed %s', theme_level)
        abort(400)
    Registry().get('theme_manager').theme_level_updated.emit()
    return '', 204


@controller_views.route('/themes', methods=['GET'])
def get_themes():
    """
    Gets a list of all existing themes.

    :return: A list of all existing themes.
    :rtype: flask.Response
    """
    log.debug('controller-v2-themes-get')
    theme_level = Registry().get('settings').value('themes/theme level')
    theme_list = []
    current_theme = ''
    if theme_level == ThemeLevel.Global:
        current_theme = Registry().get('theme_manager').global_theme
    if theme_level == ThemeLevel.Service:
        current_theme = Registry().get('service_manager').service_theme
    # Gets and appends theme list
    themes = Registry().execute('get_theme_names')
    try:
        for theme in themes[0]:
            # Gets the background path, get the thumbnail from it, and encode it to a base64 data uri
            theme_path = Registry().get('theme_manager').theme_path
            encoded_thumb = image_to_data_uri(theme_path / 'thumbnails' / f'{theme}.png')
            # Append the theme to the list
            theme_list.append({
                'name': theme,
                'selected': False,
                'thumbnail': encoded_thumb
            })
        for i in theme_list:
            if i["name"] == current_theme:
                i["selected"] = True
    except IndexError:
        log.error('Missing theme passed %s', themes)
    return jsonify(theme_list)


@controller_views.route('/themes/<theme_name>', methods=['GET'])
def get_theme_data(theme_name):
    """
    Get a theme's data.

    :param theme_name: The name of the theme to get.
    :type theme_name: str
    :return: The theme's data.
    :rtype: flask.Response
    """
    log.debug('controller-v2-theme-data-get %s', theme_name)
    themes = Registry().execute('get_theme_names')[0]
    if theme_name not in themes:
        log.error('Requested non-existent theme')
        abort(404)
    theme_data = Registry().get('theme_manager').get_theme_data(theme_name).export_theme_self_contained(True)
    return Response(theme_data, mimetype='application/json')


@controller_views.route('/live-theme', methods=['GET'])
def get_live_theme_data():
    """
    Get the live theme's data.

    :return: The live theme's data.
    :rtype: flask.Response
    """
    log.debug('controller-v2-live-theme-data-get')
    live_service_item = Registry().get('live_controller').service_item
    if live_service_item:
        theme_data = live_service_item.get_theme_data()
    else:
        theme_data = Registry().get('theme_manager').get_theme_data(None)
    self_contained_theme = theme_data.export_theme_self_contained(True)
    return Response(self_contained_theme, mimetype='application/json')


@controller_views.route('/theme', methods=['GET'])
def get_theme():
    """
    Get the current theme name.

    :return: The current theme name.
    :rtype: flask.Response
    """
    log.debug('controller-v2-theme-get')
    theme_level = Registry().get('settings').value('themes/theme level')
    if theme_level == ThemeLevel.Service:
        theme = Registry().get('settings').value('servicemanager/service theme')
    else:
        theme = Registry().get('settings').value('themes/global theme')
    return jsonify(theme)


@controller_views.route('/theme', methods=['POST'])
@login_required
def set_theme():
    """
    Set the current theme.

    :return: HTTP return code.
    :rtype: flask.Response
    """
    log.debug('controller-v2-themes-post')
    data = request.json
    theme = ''
    theme_level = Registry().get('settings').value('themes/theme level')
    if not data:
        log.error('Missing request data')
        abort(400)
    try:
        theme = str(data.get('theme'))
    except ValueError:
        log.error('Invalid data passed %s', theme)
        abort(400)
    if theme_level == ThemeLevel.Global:
        _run_theme_slot('set_global_theme', theme)
    elif theme_level == ThemeLevel.Service:
        _run_theme_slot('set_service_theme', theme)
    elif theme_level == ThemeLevel.Song:
        log.error('Unimplemented method')
        return '', 501
    return '', 204


@controller_views.route('/themes/reload', methods=['POST'])
@login_required
def reload_themes():
    """Reload freshly generated offline themes from the local theme folder."""
    log.debug('controller-v2-themes-reload')
    _run_theme_slot('reload_themes')
    return '', 204


@controller_views.route('/clear/<controller>', methods=['POST'])
@login_required
def controller_clear(controller):
    """
    Clears the slide controller display.

    :param controller: The Live or Preview controller.
    :type controller: str
    :return: HTTP return code.
    :rtype: flask.Response
    """
    log.debug('controller-v2-clear-get %s', controller)
    if controller in ['live', 'preview']:
        getattr(Registry().get(f'{controller}_controller'), f'slidecontroller_{controller}_clear').emit()
        return '', 204
    return '', 404


@controller_views.route('/display-bible', methods=['POST'])
@login_required
def controller_display_bible():
    """
    Display a Bible reference on the Live display.

    Expects JSON ``{"reference": "<book ch:verse>" | {book, chapter, verse,
    end_verse}, "language": "en"|"ak", "dual": <bool>, "version": <optional>,
    "target": "live"|"preview"}``. Language, dual and target are optional;
    ``target`` defaults to ``"live"`` for backwards compatibility.

    ``target: "preview"`` routes the generated service item to the Preview pane
    instead of the projector. The standalone AI dispatcher uses this for passive
    scripture mentions, reserving ``"live"`` for explicit "turn to / yɛnkan"
    commands. All Qt/DB work still runs on the GUI thread via
    :func:`project_reference_threadsafe`.

    :return: HTTP 204 on success, 400 on bad input, 404 if the verse cannot be shown.
    :rtype: flask.Response
    """
    from openlp.plugins.bibles.lib.listener.listener import project_reference_threadsafe
    log.debug('controller-v2-display-bible')
    data = request.json
    if not data:
        log.error('Missing request data')
        abort(400)
    reference = data.get('reference')
    dual = bool(data.get('dual', False))
    language = data.get('language')  # 'en' | 'ak' | None
    version = data.get('version')    # optional explicit override
    target = str(data.get('target') or 'live').lower()
    if target not in ('live', 'preview'):
        log.error('display-bible got unsupported target %s', target)
        abort(400)
    if not reference:
        log.error('display-bible requires a reference')
        abort(400)
    options = {
        'version': version,
        'reference': reference,
        'dual': dual,
        'language': language,
        'preview': target == 'preview',
    }
    for optional_key in ('english_version', 'akan_version'):
        if data.get(optional_key):
            options[optional_key] = data[optional_key]
    highlights = data.get('highlights')
    if isinstance(highlights, list) and highlights:
        options['highlights'] = [str(term) for term in highlights if str(term or '').strip()]
    if data.get('emphasis_tag'):
        options['emphasis_tag'] = str(data['emphasis_tag'])
    if not project_reference_threadsafe(**options):
        abort(404)
    return '', 204
