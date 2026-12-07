import { useEffect, useState } from 'react';
import api from '../../lib/api';
type Place = {name:string; latitude:number; longitude:number; elevation?:number};
export default function WeatherLocationSettings() {
  const [current,setCurrent]=useState('');
  const [query,setQuery]=useState('');
  const [places,setPlaces]=useState<Place[]>([]);
  const [selected,setSelected]=useState<Place|null>(null);
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState('');
  useEffect(()=>{let active=true;api.get('/api/cm10/weather-location').then(({data})=>{if(active)setCurrent(data.name||'Nuvarande plats');}).catch(()=>{if(active)setMessage('Kunde inte läsa väderplatsen.');});return()=>{active=false;};},[]);
  const search=async()=>{setBusy(true);setMessage('');setSelected(null);try{const {data}=await api.get('/api/cm10/weather-location/search',{params:{q:query}});setPlaces(data);if(!data.length)setMessage('Ingen ort hittades.');}catch{setMessage('Kunde inte söka efter orten.');}finally{setBusy(false);}};
  const save=async()=>{if(!selected)return;setBusy(true);setMessage('');try{const {data}=await api.patch('/api/cm10/weather-location',selected);setCurrent(data.name);setPlaces([]);setSelected(null);setMessage('Väderplatsen har sparats.');}catch{setMessage('Kunde inte spara väderplatsen.');}finally{setBusy(false);}};
  return <div className="space-y-3">
    <p className="text-sm text-gray-700 dark:text-gray-300">Väderplats: <strong>{current||'Hämtar…'}</strong></p>
    <div className="flex gap-2">
      <label className="min-w-0 flex-1"><span className="sr-only">Ort</span><input aria-label="Ort" value={query} onChange={event=>setQuery(event.target.value)} placeholder="Sök stad eller ort" className="w-full rounded-md border border-gray-300 dark:border-gray-600 bg-white dark:bg-gray-800 px-3 py-2 text-sm text-gray-900 dark:text-gray-100" /></label>
      <button type="button" onClick={search} disabled={busy||query.trim().length<2} className="rounded-md bg-blue-600 px-4 py-2 text-sm text-white disabled:opacity-50">Sök</button>
    </div>
    {places.length>0&&<div className="space-y-2">{places.map((place,index)=><label key={index} className="flex items-start gap-2 text-sm text-gray-700 dark:text-gray-300"><input type="radio" name="weather-place" checked={selected===place} onChange={()=>setSelected(place)} className="mt-1" /><span>{place.name}</span></label>)}<button type="button" onClick={save} disabled={busy||!selected} className="rounded-md bg-blue-600 px-4 py-2 text-sm text-white disabled:opacity-50">Spara ort</button></div>}
    {message&&<p role="status" className="text-sm text-gray-600 dark:text-gray-300">{message}</p>}
    <p className="text-xs text-gray-500"><a href="https://open-meteo.com/en/docs/geocoding-api" target="_blank" rel="noreferrer" className="underline">Ortsökning: Open-Meteo / GeoNames</a></p>
  </div>;
}
