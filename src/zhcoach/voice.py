"""Offline Windows SAPI voice backend on its own COM thread."""
import queue
import threading
import time
import logging
import re
from collections import deque


def timed_speech(text):
    """Shorten narration only; the UI and source instructions remain intact."""
    text=re.sub(r'\bAt (\d+:\d{2}), ',r'\1: ',text)
    text=text.replace('start building ', 'build ').replace('have ', '')
    text=text.replace('upgrade: ', 'upgrade ')
    return text


def source_deadline(text, elapsed, now):
    # Speech slots can precede later events in a preparation window. Expiry
    # must use its last actual source event, not the estimated slot or queue age.
    clocks=[int(m)*60+int(s) for m,s in re.findall(r'\bAt (\d+):(\d{2}),',text)]
    return now+max(clocks)-elapsed+8 if clocks else now+10


def recognition_payload(result):
    import win32com.client
    result=win32com.client.Dispatch(result)
    return {'text':result.PhraseInfo.GetText(),'confidence':float(result.PhraseInfo.Rule.EngineConfidence)}


class SpeechBuffer:
    def __init__(self,clock=time.monotonic):
        self.clock=clock;self.pending=deque()
    def add(self,command):
        if self.pending and self.pending[-1][1]['text']==command['text']:
            return
        if len(self.pending)>=2:
            _,removed=self.pending.popleft()
            logging.getLogger('zhcoach.voice').warning('speech_queue_replaced_stale_prompt')
            from .trace import record
            record('speech_dropped',removed.get('trace'),reason='queue_capacity',text=removed['text'])
        self.pending.append((self.clock(),command))
    def clear(self):
        self.pending.clear()
    def next(self):
        while self.pending:
            at,command=self.pending.popleft()
            deadline=command.get('expires_monotonic',at+10)
            if self.clock()<=deadline:
                return command
            logging.getLogger('zhcoach.voice').warning('speech_prompt_expired text=%s',command['text'])
            from .trace import record
            record('speech_dropped',command.get('trace'),reason='source_deadline_expired',
                   text=command['text'],expires_monotonic=deadline,generation=command.get('generation'))


class Voice:
    def __init__(self, helper, events):
        self.events = events
        from .background import EventBuffer
        self.commands = EventBuffer(capacity=32)
        self.thread = threading.Thread(target=self._worker, daemon=True)
        self.thread.start()

    def send(self, command, **kwargs):
        self.commands.put({'command': command, **kwargs})

    def close(self):
        self.send('quit')
        self.thread.join(timeout=2)

    def _worker(self):
        try:
            import pythoncom
            import win32com.client
            pythoncom.CoInitialize()
            speaker = win32com.client.Dispatch('SAPI.SpVoice')
            voices = speaker.GetVoices()
            voice_names = [voices.Item(i).GetDescription() for i in range(voices.Count)]
            logging.getLogger('zhcoach.voice').info('speech_output_ready voices=%s',voice_names)
            recognizer=audio=context=sink=None
            devices=[];engine_names=[]
            owner = self
            state = {'listening': False, 'ptt': False, 'utterance_ptt': False, 'speaking': False, 'silence_until': 0, 'ptt_until': 0,'wake':'Coach'}
            speech = SpeechBuffer()

            class RecognitionEvents:
                def OnPhraseStart(self, stream, position):
                    state['utterance_ptt'] = state['ptt']

                def OnRecognition(self, stream, position, kind, result):
                    now = time.monotonic()
                    if not state['listening']:
                        return
                    try:
                        payload=recognition_payload(result)
                        confidence = payload['confidence']
                        if confidence < .65:return
                        if state['speaking'] or now<state['silence_until']:
                            # A high-confidence wake phrase can interrupt a long
                            # coaching prompt. Ordinary game chatter cannot.
                            from .commands import normalise
                            if not state['utterance_ptt'] and (confidence<.85 or not normalise(payload['text']).startswith(normalise(state['wake'])+' ')):
                                return
                        owner.events.put({'kind': 'recognized', 'text': payload['text'],
                                          'confidence': confidence, 'ptt': state['utterance_ptt'] or now < state['ptt_until']})
                    except Exception as error:
                        logging.getLogger('zhcoach.voice').exception('recognition_callback_failed')
                        owner.events.put({'kind':'error','message':'Speech recognition: '+str(error)})

            try:
                recognizer = win32com.client.gencache.EnsureDispatch('SAPI.SpInprocRecognizer')
                recognizer.State = 0
                audio = recognizer.GetAudioInputs()
                devices = [{'id': i, 'name': audio.Item(i).GetDescription()} for i in range(audio.Count)]
                engines = recognizer.GetRecognizers()
                engine_names = [engines.Item(i).GetDescription() for i in range(engines.Count)]
                context = recognizer.CreateRecoContext()
                sink = win32com.client.WithEvents(context, RecognitionEvents)
            except Exception:
                logging.getLogger('zhcoach.voice').warning('recognition_unavailable_output_continues',exc_info=True)
                recognizer=audio=context=sink=None;devices=[];engine_names=[]
                self.events.put({'kind':'error','message':'Microphone recognition unavailable; spoken coaching output remains available.'})
            self.events.put({'kind': 'devices', 'devices': devices, 'voices': voice_names, 'recognizers': engine_names})
            grammar = None
            quitting = False
            while not quitting:
                pythoncom.PumpWaitingMessages()
                # RunningState reads 0 for up to ~150 ms after an async Speak, before
                # audio starts; treating that as "finished" logged 0.02 s calls
                # (5 Dec). WaitUntilDone(0) is False until the queued text has played.
                is_speaking = not speaker.WaitUntilDone(0)
                if state['speaking'] and not is_speaking:
                    from .trace import record
                    record('speech_finished',state.get('speech_trace'),generation=state.get('speech_generation'),
                           duration_seconds=time.monotonic()-state.get('speech_started_at',time.monotonic()))
                    state['silence_until'] = time.monotonic() + .8
                    state['speaking'] = False
                    self.events.put({'kind':'speech_finished','step_id':state.get('speech_step'),'generation':state.get('speech_generation')})
                while True:
                    try:
                        command = self.commands.get_nowait()
                    except queue.Empty:
                        break
                    try:
                        kind = command['command']
                        if kind == 'quit':
                            if recognizer:recognizer.State = 0
                            speaker.Speak('', 3)
                            quitting = True
                        elif kind == 'cancel':
                            speech.clear()
                            speaker.Speak('', 3)
                            state['silence_until'] = time.monotonic() + .8
                            state['speaking'] = False
                        elif kind == 'speak':
                            speech.add(command)
                        elif kind == 'listen':
                            if command['enabled'] and recognizer is None:
                                raise ValueError('Microphone recognition unavailable; spoken coaching output remains available.')
                            state['listening'] = bool(command['enabled'])
                            if recognizer:recognizer.State = 1 if state['listening'] and grammar else 0
                        elif kind == 'ptt':
                            state['ptt'] = bool(command['held'])
                            if state['ptt']:
                                speech.clear()
                                speaker.Speak('', 3)
                                state['silence_until'] = 0
                                state['speaking'] = False
                            else:
                                state['ptt_until'] = time.monotonic() + 1.2
                        elif kind == 'configure':
                            if recognizer is None:
                                raise ValueError('Microphone recognition unavailable; spoken coaching output remains available.')
                            state['wake']=command.get('wake','Coach')
                            recognizer.State = 0
                            device = int(command['device'])
                            if audio.Count == 0:
                                raise ValueError('No Windows microphone input is available.')
                            if 0 <= device < audio.Count:
                                recognizer.AudioInput = audio.Item(device)
                            else:
                                category = win32com.client.Dispatch('SAPI.SpObjectTokenCategory')
                                category.SetId(r'HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech\AudioInput', False)
                                token = win32com.client.Dispatch('SAPI.SpObjectToken')
                                token.SetId(category.Default)
                                recognizer.AudioInput = token
                            grammar = context.CreateGrammar(1)
                            rule = grammar.Rules.Add('commands', 1 | 32, 1)
                            for phrase in sorted(set(command['phrases'])):
                                rule.InitialState.AddWordTransition(None, phrase)
                            from .detection import ALIASES
                            from .commands import normalise
                            from .stats import map_identity
                            # Shared grammar states accept every army/map combination
                            # without enumerating tens of thousands of full sentences.
                            wake_state=rule.AddState();own_state=rule.AddState();versus_state=rule.AddState();enemy_state=rule.AddState()
                            rule.InitialState.AddWordTransition(wake_state,command.get('wake','Coach'))
                            armies=sorted({a for values in ALIASES.values() for a in values})
                            for army in armies:wake_state.AddWordTransition(own_state,army)
                            own_state.AddWordTransition(versus_state,'versus')
                            own_state.AddWordTransition(versus_state,'vs')
                            for army in armies:versus_state.AddWordTransition(enemy_state,army)
                            for name in sorted({normalise(map_identity(m)) for m in command.get('maps',[]) if m!='Unknown'}):
                                enemy_state.AddWordTransition(None,name)
                            grammar.Rules.Commit()
                            grammar.CmdSetRuleState('commands', 1)
                            recognizer.State = 1 if state['listening'] else 0
                            self.events.put({'kind':'ready', 'message':'Offline Windows SAPI ready'})
                    except Exception as error:
                        logging.getLogger('zhcoach.voice').exception('voice_command_failed')
                        self.events.put({'kind':'error', 'message':'Voice: '+str(error)})
                if not state['speaking'] and not quitting:
                    command = speech.next()
                    if command:
                        speaker.Volume=int(command['volume']);speaker.Rate=int(command.get('rate',0))
                        if command.get('voice') in voice_names:
                            speaker.Voice=voices.Item(voice_names.index(command['voice']))
                        state['speaking']=True
                        stream=speaker.Speak(command['text'],1)  # Async, without purge.
                        state['speech_trace']=command.get('trace');state['speech_generation']=command.get('generation')
                        state['speech_step']=command.get('step_id')
                        state['speech_started_at']=time.monotonic()
                        from .trace import record
                        record('speech_started',command.get('trace'),generation=command.get('generation'),stream=stream,
                               text=command['text'],expires_monotonic=command.get('expires_monotonic'),
                               voice=speaker.Voice.GetDescription(),rate=speaker.Rate,
                               evidence='SAPI output submitted; physical audibility requires loopback/user confirmation')
                        logging.getLogger('zhcoach.voice').info('speech_started stream=%s text=%s',stream,command['text'])
                        self.events.put({'kind':'speech_started','text':command['text'],'stream':stream,'step_id':command.get('step_id'),'generation':command.get('generation')})
                time.sleep(.02)
            grammar, sink, context, recognizer, speaker = None, None, None, None, None
            pythoncom.CoUninitialize()
        except Exception as error:
            logging.getLogger('zhcoach.voice').exception('voice_worker_failed')
            self.events.put({'kind': 'error', 'message': 'Offline Windows speech unavailable: ' + str(error)})

