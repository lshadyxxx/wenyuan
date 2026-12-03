import hashlib
from uuid import UUID, uuid4
from sqlalchemy.orm import Session
from sqlalchemy import select
from app.modules.ingestion.models import ParsingArtifact, ProcessingGeneration
from app.processing.normalization.output import ParsedOutput, serialize_output
from support.generations import world, completed


def preview(world):
    doc, _, _ = completed(world)
    with Session(world[2]) as db:
        generation = db.scalar(select(ProcessingGeneration).where(ProcessingGeneration.document_id == UUID(doc['id'])))
        output = ParsedOutput(markdown='真实来源文字', resources={}, units=[dict(text='真实来源文字', locator=dict(kind='block',block_index=0,block_kind='paragraph'))], segments=[dict(locator=dict(kind='block',block_index=0,block_kind='paragraph'),status='ok')], diagnostics=[], raw_artifact=dict(data=b'raw',extension='txt',media_type='text/plain'))
        data=serialize_output(output)
        item=db.scalar(select(ParsingArtifact).where(ParsingArtifact.attempt_id==generation.attempt_id, ParsingArtifact.name=='__parsed_output.json'))
        item.size_bytes=len(data); item.sha256=hashlib.sha256(data).hexdigest(); item.object_key='view-envelope'
        db.add(item); db.commit(); world[1].objects[item.object_key]=data
        return doc, str(generation.id),str(generation.attempt_id)


def test_view_is_hash_verified_and_generation_pinned(world):
    doc,generation,attempt=preview(world)
    path=f"/api/v1/files/{doc['source_file_id']}/view?version={doc['sha256']}&generation_id={generation}"
    result=world[0].get(path)
    assert result.status_code==200,result.text
    body=result.json()
    assert body['units'][0]['text']=='真实来源文字'
    assert body['attempt_id']==attempt and body['generation_id']==generation
    assert world[0].get(path+'&attempt_id='+str(uuid4())).status_code==404
    assert world[0].get(path.replace(doc['sha256'],'0'*64)).status_code==409
    assert world[0].get(path.replace(doc['source_file_id'],str(uuid4()))).status_code==404
    world[1].objects['view-envelope']=b'tampered'
    assert world[0].get(path).status_code==503


def test_view_does_not_borrow_missing_generation(world):
    doc,_,_=preview(world)
    path=f"/api/v1/files/{doc['source_file_id']}/view?version={doc['sha256']}&generation_id={uuid4()}"
    assert world[0].get(path).status_code==404



def test_view_reads_actual_prefixed_resources_and_rejects_metadata_tampering(world):
    from io import BytesIO
    from PIL import Image
    doc, generation, attempt = preview(world)
    image = BytesIO()
    Image.new('RGB', (2, 2), 'white').save(image, 'PNG')
    content = image.getvalue()
    digest = hashlib.sha256(content).hexdigest()
    with Session(world[2]) as db:
        envelope = db.scalar(select(ParsingArtifact).where(ParsingArtifact.attempt_id == UUID(attempt), ParsingArtifact.name == '__parsed_output.json'))
        from app.processing.normalization.output import deserialize_output
        output = deserialize_output(world[1].objects['view-envelope'])
        output.resources['images/page.png'] = content
        data = serialize_output(output)
        envelope.size_bytes = len(data); envelope.sha256 = hashlib.sha256(data).hexdigest()
        resource = ParsingArtifact(id=uuid4(), attempt_id=UUID(attempt), name='files/images/page.png', kind='image', media_type='image/png', bucket=envelope.bucket, object_key='view-image', size_bytes=len(content), sha256=digest)
        db.add(resource); db.commit()
        resource_id = resource.id
        world[1].objects['view-envelope'] = data
        world[1].objects['view-image'] = content
    path = f"/api/v1/files/{doc['source_file_id']}/view?version={doc['sha256']}&generation_id={generation}"
    response = world[0].get(path)
    assert response.status_code == 200, response.text
    assert response.json()['resources'] == [dict(reference='images/page.png', url=f"/api/v1/documents/{doc['id']}/artifacts/{resource_id}", sha256=digest, media_type='image/png')]
    with Session(world[2]) as db:
        item = db.get(ParsingArtifact, resource_id)
        item.sha256 = '0' * 64
        db.commit()
    assert world[0].get(path).status_code == 409


def test_view_rejects_manifest_from_another_original(world):
    from app.processing.normalization.output import deserialize_output
    from app.processing.normalization.source_manifest import build_source_manifest, serialize_source_manifest
    doc, generation, attempt = preview(world)
    output = deserialize_output(world[1].objects['view-envelope'])
    manifest = build_source_manifest(original_filename='other.txt', original_media_type='text/plain', original_data=b'raw', adapter_name='test', adapter_version='1', entries=[], derived={})
    output.artifacts['source-manifest.json'] = serialize_source_manifest(manifest)
    data = serialize_output(output)
    with Session(world[2]) as db:
        item = db.scalar(select(ParsingArtifact).where(ParsingArtifact.attempt_id == UUID(attempt), ParsingArtifact.name == '__parsed_output.json'))
        item.size_bytes = len(data); item.sha256 = hashlib.sha256(data).hexdigest()
        db.commit()
    world[1].objects['view-envelope'] = data
    path = f"/api/v1/files/{doc['source_file_id']}/view?version={doc['sha256']}&generation_id={generation}"
    assert world[0].get(path).status_code == 409
