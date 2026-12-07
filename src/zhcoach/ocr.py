"""Windows OCR through normal WinRT Python bindings; no shell or policy changes."""
import asyncio
from pathlib import Path


class _LocalModel:
    """Bundled CPU ONNX fallback for numeric overlays rejected by Windows OCR."""
    def __init__(self):
        from rapidocr import RapidOCR
        self.engine=RapidOCR(params={'Global.log_level':'error',
                                    'EngineConfig.onnxruntime.intra_op_num_threads':2,
                                    'EngineConfig.onnxruntime.inter_op_num_threads':1})
    def read(self,image,numeric=False):
        result=self.engine(image if not isinstance(image,(str,Path)) else str(image),use_det=not numeric,use_cls=not numeric)
        lines=[]
        if result.txts is not None:
            boxes=getattr(result,'boxes',None)
            if boxes is None:boxes=[[[0,0],[1,0],[1,1],[0,1]]]*len(result.txts)
            for box,text,score in zip(boxes,result.txts,result.scores):
                if score<.85:continue
                lines.append({'text':text,'x':float(min(p[0] for p in box)),
                              'y':float(min(p[1] for p in box)),
                              'height':float(max(p[1] for p in box)-min(p[1] for p in box)),
                              'confidence':float(score)})
        return {'text':' '.join(l['text'] for l in lines),'lines':lines,'source':'local CPU ONNX OCR'}


def _numeric_worker(requests,responses):
    """Separate native runtimes: Windows OCR loads a conflicting ONNX DLL in-process."""
    try:
        model=_LocalModel()
        import numpy as np
        model.read(np.full((48,320,3),255,dtype=np.uint8),numeric=True)
        while True:
            request=requests.get()
            if request is None:break
            token,pixels,numeric=request
            try:responses.put({'token':token,'result':model.read(pixels,numeric=numeric)})
            except Exception as error:responses.put({'token':token,'error':str(error)})
    except Exception as error:responses.put({'error':str(error)})


class LocalOCR:
    def __init__(self):
        import multiprocessing
        context=multiprocessing.get_context('spawn')
        self.requests=context.Queue(maxsize=1);self.responses=context.Queue(maxsize=2);self.token=0
        self.process=context.Process(target=_numeric_worker,args=(self.requests,self.responses),daemon=True)
        self.process.start()
    def read(self,image,timeout=2,numeric=False):
        import queue
        import time
        if not self.process.is_alive():raise ValueError('Local numeric OCR worker stopped.')
        self.token+=1;token=self.token
        if hasattr(image,'convert'):
            import numpy as np
            image=np.asarray(image.convert('RGB'))
        elif isinstance(image,(str,Path)):image=str(Path(image).resolve())
        try:self.requests.put_nowait((token,image,numeric))
        except queue.Full:raise ValueError('Numeric OCR busy; skipping this observation.')
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            try:response=self.responses.get(timeout=max(.01,deadline-time.monotonic()))
            except queue.Empty:break
            if 'token' in response and response['token']!=token:continue
            if 'error' in response:raise ValueError(response['error'])
            return response['result']
        raise ValueError('Numeric OCR observation timed out; coaching clock continues independently.')
    def close(self):
        try:self.requests.put_nowait(None)
        except __import__('queue').Full:pass
        self.process.join(timeout=2)
        if self.process.is_alive():self.process.terminate()


class PixelOCR:
    """One background-thread WinRT engine; no temporary files or UI activation."""
    def __init__(self):
        from winrt.windows.media.ocr import OcrEngine
        self.engine=OcrEngine.try_create_from_user_profile_languages()
        if self.engine is None:raise ValueError('No Windows OCR language is installed.')
        self.runner=asyncio.Runner()

    def read(self,image):
        async def recognise():
            from winrt.windows.graphics.imaging import SoftwareBitmap,BitmapPixelFormat,BitmapAlphaMode
            from winrt.windows.storage.streams import DataWriter
            writer=DataWriter()
            writer.write_bytes(image.convert('RGBA').tobytes('raw','BGRA'))
            bitmap=SoftwareBitmap(BitmapPixelFormat.BGRA8,image.width,image.height,BitmapAlphaMode.IGNORE)
            try:
                bitmap.copy_from_buffer(writer.detach_buffer())
                result=await self.engine.recognize_async(bitmap)
                lines=[]
                for line in result.lines:
                    words=list(line.words)
                    if words:lines.append({'text':line.text,'x':min(w.bounding_rect.x for w in words),
                                           'y':min(w.bounding_rect.y for w in words),
                                           'height':max(w.bounding_rect.height for w in words)})
                return {'text':result.text,'lines':lines,'language':self.engine.recognizer_language.language_tag}
            finally:bitmap.close();writer.close()
        return self.runner.run(recognise())

    def close(self):self.runner.close()


def read_image(helper, image):
    async def recognise():
        from winrt.windows.storage import StorageFile, FileAccessMode
        from winrt.windows.graphics.imaging import BitmapDecoder
        from winrt.windows.media.ocr import OcrEngine
        file = await StorageFile.get_file_from_path_async(str(Path(image).resolve()))
        stream = await file.open_async(FileAccessMode.READ)
        try:
            decoder = await BitmapDecoder.create_async(stream)
            bitmap = await decoder.get_software_bitmap_async()
            engine = OcrEngine.try_create_from_user_profile_languages()
            if engine is None:
                raise ValueError('No Windows OCR language is installed.')
            try:
                result = await engine.recognize_async(bitmap)
                lines=[]
                for line in result.lines:
                    words=list(line.words)
                    if words:
                        lines.append({'text':line.text,'x':min(w.bounding_rect.x for w in words),
                                      'y':min(w.bounding_rect.y for w in words),
                                      'height':max(w.bounding_rect.height for w in words)})
                return {'text': result.text, 'lines':lines, 'language': engine.recognizer_language.language_tag}
            finally:
                bitmap.close()
        finally:
            stream.close()
    try:
        return asyncio.run(recognise())
    except Exception as error:
        raise ValueError('Windows OCR: '+str(error)) from error

