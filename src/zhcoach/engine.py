"""Deterministic timing; all state changes are serialized under one lock."""
import threading
import time


class CoachEngine:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.RLock()
        self.build = None
        self.running = False
        self.started = 0
        self.offset = 0
        self.mode = 'Ready'
        self.current = None
        self.message = 'Select your matchup and a training plan.'
        self.status = {}
        self.completed = {}
        self.logs = []
        self.pending_question = False
        self.question = None
        self.focus_waiting = False
        self.last_tick = 0
        self.generation = 0
        self.checkpoint=None;self.end_authorizer=None

    def changed(self):
        if self.checkpoint:
            try:self.checkpoint()
            except Exception:
                self.mode='Persistence failure'
                self.message='Coaching paused: session checkpoint could not be saved.'
                raise

    def restore(self,build,state,elapsed,status):
        with self.lock:
            if self.running:raise ValueError('Cannot overwrite active session')
            self.build=build;self.status=status;self.completed=dict(state['completed']);self.logs=list(state['logs'])
            self.current=state['current'];self.message=state['message'];self.mode=state['mode']
            self.pending_question=state.get('pending_question',False);self.question=state.get('question')
            self.focus_waiting=state.get('focus_waiting',False)
            self.generation=state['generation']+1;self.offset=elapsed;self.started=self.clock();self.running=True

    def elapsed(self):
        with self.lock:
            return max(0, self.offset + (self.clock() - self.started if self.running else 0))

    def load(self, build):
        with self.lock:
            if self.running:
                raise ValueError('End the match before changing the training plan')
            self.build = build
            self.reset()

    def reset(self):
        with self.lock:
            if self.running:raise ValueError('ACTIVE_MATCH: cannot reset live session')
            self.generation += 1
            self.status = {s.id: 'pending' for s in self.build.steps} if self.build else {}
            self.completed = {}
            self.logs = []
            self.running = False
            self.offset = 0
            self.mode = 'Ready'
            self.current = None
            self.pending_question = self.focus_waiting = False
            self.question = None
            self.message = 'Ready. Start when you can control your units.'
            self.changed()

    def start(self):
        with self.lock:
            if not self.build:
                raise ValueError('Select a training plan first')
            if not self.running:
                self.generation += 1
                self.started = self.clock()
                self.running = True
                self.mode = 'Coaching'
                self.last_tick = self.elapsed()
                self.changed()

    def end(self):
        with self.lock:
            if self.end_authorizer and not self.end_authorizer():raise ValueError('ACTIVE_MATCH: end requires verified lifecycle evidence')
            self.generation += 1
            self.offset = self.elapsed()
            self.running = False
            self.mode = 'Ended'
            self.logs.append({'kind': 'end', 'time': self.offset})
            self.changed()

    def sync(self, value):
        if not 0 <= value <= 86400:
            raise ValueError('Timer must be between 0 and 86400 seconds')
        with self.lock:
            self.offset = value
            self.started = self.clock()
            self.last_tick = value
            self.logs.append({'kind': 'sync', 'time': value})
            self.changed()

    def tick(self):
        with self.lock:
            if not self.running or self.mode != 'Coaching':
                return None
            now = self.elapsed()
            if self.build.metadata.get('timing') == 'acknowledged':
                if self.current is not None:
                    return None
                chosen = next((s for s in self.build.steps if self.status[s.id] == 'pending'), None)
                if not chosen:
                    return None
                self.current = chosen.id
                self.status[chosen.id] = 'prompted'
                self.message = chosen.instruction
                self.logs.append({'kind': 'prompt', 'time': now, 'id': chosen.id})
                self.changed()
                return self.message
            due = [s for s in self.build.steps if self.status[s.id] == 'pending' and s.at - s.lead <= now]
            if not due:
                return None
            # Late prompts never accumulate as spoken instructions. Keep one recent action.
            recent = [s for s in due if now - s.at <= 8]
            chosen = min(recent, key=lambda s: (s.at-s.lead, s.priority)) if recent else None
            for s in due:
                if s is chosen:self.status[s.id]='prompted'
                elif s not in recent:self.status[s.id]='missed'
            self.last_tick = now
            if chosen:
                self.current = chosen.id
                self.message = chosen.instruction
            else:
                self.message = 'Some prompts were missed; say “what next” for one action.'
            self.logs.append({'kind': 'prompt' if chosen else 'missed', 'time': now, 'id': self.current if chosen else None})
            self.changed()
            return self.message

    def confirm(self, skipped=False):
        with self.lock:
            if self.pending_question:
                self.message = ('Tell me: I have a builder, I have a Command Center, or no builder or Command Center.' if self.question == 'builder' else 'Tell me production or economy.')
                return self.message
            if self.focus_waiting and self.current is None:
                self.focus_waiting = False
                self.message = 'Focus check acknowledged; say resume coaching when ready.'
                return self.message
            if self.current:
                self.status[self.current] = 'skipped' if skipped else 'completed'
                if not skipped:
                    self.completed[self.current] = self.elapsed()
                self.logs.append({'kind': 'skip' if skipped else 'confirmed', 'id': self.current, 'time': self.elapsed()})
                self.current = None
                self.focus_waiting = False
                self.message = ('Acknowledged; say “what next” when ready.' if self.build.metadata.get('timing') == 'acknowledged' else 'Acknowledged; timed prompts continue automatically.')
            else:
                self.message = 'No current action to confirm.'
            self.changed()
            return self.message

    def focus(self, context=None):
        with self.lock:
            if self.mode=='Coaching':self.generation+=1
            self.mode = 'Anti-Freeze'
            if self.focus_waiting:
                return self.message
            self.focus_waiting = True
            eligible = [s for s in self.build.steps if self.status[s.id] not in ('completed', 'skipped') and (self.build.metadata.get('timing') == 'acknowledged' or s.at - s.lead <= self.elapsed())] if self.build else []
            if context:
                self.pending_question = False
                self.question = None
                self.current = None
                self.message = {'production': 'Check one production queue and choose your next unit.',
                                'economy': 'Check that your supply collectors are working.'}[context]
            elif eligible:
                if self.build.metadata.get('timing')=='acknowledged':
                    chosen=min(eligible,key=lambda s:(s.priority,s.at))
                else:
                    chosen=max(eligible,key=lambda s:s.at)
                    upcoming=next((s for s in self.build.steps if s.at>self.elapsed() and self.status[s.id]=='pending'),None)
                    if upcoming and self.elapsed()-chosen.at>20:chosen=upcoming
                self.current = chosen.id
                self.status[chosen.id] = 'prompted'
                self.message = chosen.instruction.split(';',1)[0].rstrip('.')+'.'
                if self.message.startswith('Unit-out goal: '):
                    self.message='Check production for '+self.message[len('Unit-out goal: '):].split(' x')[0].rstrip('.')+'.'
            else:
                self.current = None
                self.pending_question = True
                self.message = 'What needs attention: production or economy?'
            self.logs.append({'kind': 'focus', 'time': self.elapsed(), 'message': self.message})
            self.changed()
            return self.message

    def command(self, action):
        with self.lock:
            if action == 'next' and self.build and self.build.metadata.get('timing') != 'acknowledged':
                # An information request must not pause automatic coaching or
                # acknowledge/consume the next scheduled step.
                now=self.elapsed()
                upcoming=next((s for s in self.build.steps if self.status[s.id]=='pending' and s.at>=now-8),None)
                self.message=upcoming.instruction if upcoming else 'The sourced opening has no further timed steps.'
                self.logs.append({'kind':'next_requested','time':now,'id':upcoming.id if upcoming else None})
                return self.message
            if action in ('stuck', 'next', 'behind', 'focus'):
                return self.focus()
            if action in ('production', 'economy'):
                self.focus_waiting = False
                return self.focus(action)
            if action in ('have_builder', 'have_cc', 'no_builder'):
                if self.question != 'builder':
                    return self.message
                self.question = None
                self.pending_question = False
                self.focus_waiting = True
                self.message = {'have_builder': 'Move your remaining builder to safety.',
                                'have_cc': 'Check your Command Center queue for a replacement builder.',
                                'no_builder': 'Preserve your army and use your remaining production.'}[action]
                self.logs.append({'kind': 'user_reported_recovery', 'time': self.elapsed(), 'response': action})
                return self.message
            if action == 'repeat':
                return self.message
            if action == 'done':
                return self.confirm()
            if action == 'skip':
                return self.confirm(True)
            if action == 'pause':
                self.generation += 1
                self.mode = 'Paused coaching'
                self.message = 'Coaching paused; the match timer continues.'
            elif action == 'resume':
                self.mode = 'Coaching' if self.running else 'Ready'
                self.pending_question = self.focus_waiting = False
                self.question = None
                self.message = 'Coaching resumed.'
            elif action == 'lost_dozer':
                self.generation += 1
                self.mode = 'Anti-Freeze'
                self.current = None
                self.pending_question = self.focus_waiting = True
                self.question = 'builder'
                self.message = 'Do you still have a builder or a Command Center?'
            elif action == 'reset':
                self.generation += 1
                self.mode = 'Anti-Freeze'
                self.current = None
                self.pending_question = self.focus_waiting = True
                self.question = None
                self.message = 'What needs attention: production or economy?'
            elif action == 'start':
                self.start()
                self.message = 'Match timer started.'
            elif action == 'end':
                self.end()
                self.message = 'Match ended; save your training report.'
            else:
                self.message = 'Command not recognised.'
            self.changed()
            return self.message

    def snapshot(self):
        with self.lock:
            next_step = next((s for s in self.build.steps if self.status[s.id] == 'pending' and (not self.running or self.build.metadata.get('timing') == 'acknowledged' or s.at - s.lead > self.elapsed())), None) if self.build else None
            return {'elapsed': self.elapsed(), 'mode': self.mode, 'message': self.message,
                    'current': self.current, 'next': next_step, 'status': dict(self.status),
                    'completed': dict(self.completed), 'logs': list(self.logs),
                    'pending_question':self.pending_question,'question':self.question,'focus_waiting':self.focus_waiting}
